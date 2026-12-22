//! Optional isolated Docker HLS jobs. In the default Compose deployment
//! Lightrays runs its own FFmpeg and no component needs a Docker socket.
use super::{files, gpu::Gpu};
use axum::http::StatusCode;
use bollard::{
    container::{
        Config, CreateContainerOptions, ListContainersOptions, LogsOptions, RemoveContainerOptions,
    },
    image::CreateImageOptions,
    models::{DeviceMapping, HostConfig, Mount, MountTypeEnum},
    Docker,
};
use futures::StreamExt;
use std::{
    collections::HashMap,
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
    time::Duration,
};
use tokio::sync::oneshot;

const DEFAULT_IMAGE: &str = "lscr.io/linuxserver/ffmpeg:latest";
const OWNER: &str = "io.streamarr.lightrays.media-owner";

pub fn required() -> bool {
    std::env::var("LIGHTRAYS_MEDIA_RUNTIME").as_deref() == Ok("docker")
}

pub struct DockerMedia {
    docker: Docker,
    roots: Vec<(PathBuf, String)>,
    owner: String,
}

pub struct Plan {
    docker: Docker,
    owner: String,
    image: String,
    input: String,
    host_config: HostConfig,
    nvidia: bool,
}

fn image_allowed(image: &str) -> bool {
    // The operator, not the web client, decides which repositories may execute.
    let repo = image.split([':', '@']).next().unwrap_or("");
    repo == "lscr.io/linuxserver/ffmpeg"
        && crate::runtime::launch::validate_docker_image(image).is_ok()
}

fn mount(source: &str, target: &str, ro: bool) -> Mount {
    Mount {
        source: Some(source.into()),
        target: Some(target.into()),
        typ: Some(MountTypeEnum::BIND),
        read_only: Some(ro),
        ..Default::default()
    }
}

impl DockerMedia {
    pub async fn configured(state: &crate::server::state::AppState) -> Option<Self> {
        if !required() {
            return None;
        }
        let docker = if let Some(runtime) = &state.runtime {
            runtime.docker_client()?
        } else {
            // Access for isolated transcodes alone never enables game creation
            // or sweeps existing game containers during reconciliation.
            crate::runtime::docker::DockerRunner::connect().ok()?
        };
        let info = crate::runtime::docker::inspect_self(&docker).await.ok()?;
        let roots: Vec<_> = info
            .mounts?
            .into_iter()
            .filter_map(|m| {
                let dest = PathBuf::from(m.destination?);
                let source = m.source?;
                if !Path::new(&source).is_absolute() || source == "/" {
                    return None;
                }
                if dest == Path::new("/temp") || files::input_path(&dest.join("media")) {
                    Some((dest, source))
                } else {
                    None
                }
            })
            .collect();
        if !roots.iter().any(|(path, _)| path == Path::new("/temp")) {
            return None;
        }
        let labels = info.config?.labels.unwrap_or_default();
        let owner = format!(
            "{}:{}:{}",
            labels
                .get("com.docker.compose.project")
                .map(String::as_str)
                .unwrap_or("standalone"),
            labels
                .get("com.docker.compose.service")
                .map(String::as_str)
                .unwrap_or("lightrays"),
            std::env::var("LIGHTRAYS_INSTANCE")
                .ok()
                .filter(|name| !name.is_empty())
                .or(info.name)
                .or(info.id)?
        );
        let filter = ListContainersOptions::<String> {
            all: true,
            filters: HashMap::from([("label".into(), vec![format!("{OWNER}={owner}")])]),
            ..Default::default()
        };
        if let Ok(orphaned) = docker.list_containers(Some(filter)).await {
            for id in orphaned.into_iter().filter_map(|item| item.id) {
                remove(&docker, &id).await;
            }
        }
        Some(Self {
            docker,
            roots,
            owner,
        })
    }

    pub fn plan(
        &self,
        input: &str,
        image: Option<&str>,
        gpu: Option<&Gpu>,
    ) -> Result<Plan, StatusCode> {
        let image = image.filter(|v| !v.is_empty()).unwrap_or(DEFAULT_IMAGE);
        if !image_allowed(image) || !files::input_path(Path::new(input)) {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        let (root, source) = self
            .roots
            .iter()
            .filter(|(root, _)| Path::new(input).starts_with(root))
            .max_by_key(|(p, _)| p.components().count())
            .ok_or(StatusCode::NOT_FOUND)?;
        let (_, output) = self
            .roots
            .iter()
            .find(|(root, _)| root == Path::new("/temp"))
            .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        // Bind the runner's trusted root, never a request-controlled host path.
        // A replaced symlink in the library cannot mount a host file into the job.
        let mut cfg = HostConfig {
            mounts: Some(vec![
                mount(source, &root.to_string_lossy(), true),
                mount(output, "/temp", false),
            ]),
            network_mode: Some("none".into()),
            readonly_rootfs: Some(true),
            cap_drop: Some(vec!["ALL".into()]),
            security_opt: Some(vec!["no-new-privileges".into()]),
            tmpfs: Some(HashMap::from([(
                "/tmp".into(),
                "rw,nosuid,nodev,noexec,size=64m,mode=1777".into(),
            )])),
            pids_limit: Some(512),
            ..Default::default()
        };
        let mut nvidia = false;
        if let Some(card) = gpu {
            if let Some(request) = card.request() {
                nvidia = true;
                cfg.device_requests = Some(vec![request]);
            } else if let Some(node) = card.render.as_ref() {
                let info = std::fs::metadata(node).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
                cfg.devices = Some(vec![DeviceMapping {
                    path_on_host: Some(node.clone()),
                    path_in_container: Some(node.clone()),
                    cgroup_permissions: Some("rw".into()),
                }]);
                cfg.group_add = Some(vec![info.gid().to_string()]);
            }
        }
        Ok(Plan {
            docker: self.docker.clone(),
            owner: self.owner.clone(),
            image: image.to_owned(),
            input: input.to_string(),
            host_config: cfg,
            nvidia,
        })
    }
}

async fn remove(docker: &Docker, id: &str) {
    if let Err(e) = docker
        .remove_container(
            id,
            Some(RemoveContainerOptions {
                force: true,
                ..Default::default()
            }),
        )
        .await
    {
        log::warn!("Failed to remove media container: {e}");
    }
}

impl Plan {
    pub async fn run(
        self,
        id: &str,
        witness: String,
        args: Vec<String>,
        mut cancel: oneshot::Receiver<()>,
        ready: oneshot::Sender<()>,
    ) -> anyhow::Result<(bool, String)> {
        let docker = &self.docker;
        if docker.inspect_image(&self.image).await.is_err() {
            let pull = CreateImageOptions {
                from_image: self.image.as_str(),
                ..Default::default()
            };
            let mut events = docker.create_image(Some(pull), None, None);
            while let Some(event) = events.next().await {
                event?;
            }
        }
        let options = CreateContainerOptions {
            name: format!("streamarr-hls-{id}"),
            platform: None,
        };
        // The script is constant. $1 is a positional argument, never shell text.
        // Give the subtitle filter a fixed pathname without escaping filenames.
        let config = Config::<String> {
            image: Some(self.image),
            user: Some("1001:1001".into()),
            labels: Some(HashMap::from([(OWNER.into(), self.owner)])),
            host_config: Some(self.host_config),
            env: self
                .nvidia
                .then(|| vec!["NVIDIA_DRIVER_CAPABILITIES=compute,video,utility".into()]),
            entrypoint: Some(vec![
                "/bin/sh".into(),
                "-ec".into(),
                // Keep a read lock on fd 9 across exec. Recheck inode and job
                // after locking so delayed starts cannot write to a newer job.
                r#"exec 9<"$2"
flock -sn 9
test "$2" -ef /proc/self/fd/9
read -r job <&9
test "$job" = "$3"
ln -s -- "$1" /tmp/streamarr-input
shift 3
exec /usr/local/bin/ffmpeg "$@""#
                    .into(),
                "ffmpeg".into(),
                self.input,
                witness,
                id.to_owned(),
            ]),
            cmd: Some(args),
            ..Default::default()
        };
        let name = docker.create_container(Some(options), config).await?.id;
        let result = async {
            docker.start_container::<String>(&name, None).await?;
            let _ = ready.send(());
            let mut waiter = docker.wait_container::<String>(&name, None);
            let ok = tokio::select! {
                code=waiter.next()=>matches!(code, Some(Ok(s)) if s.status_code==0),
                _=&mut cancel=>false,
                _=tokio::time::sleep(Duration::from_secs(86400))=>false,
            };
            let mut logs = docker.logs(
                &name,
                Some(LogsOptions {
                    stderr: true,
                    tail: "40",
                    ..Default::default()
                }),
            );
            let mut output = String::new();
            while let Some(Ok(line)) = logs.next().await {
                output.push_str(&line.to_string());
                if output.len() >= 16384 {
                    break;
                }
            }
            Ok((ok, output))
        }
        .await;
        remove(docker, &name).await;
        result
    }
}

#[test]
fn repository_is_pinned_before_pulling() {
    assert!(image_allowed(DEFAULT_IMAGE));
    assert!(!image_allowed("lscr.io/linuxserver/ffmpeg-other:latest"));
    assert!(!image_allowed("other.example.org/ffmpeg"));
}
