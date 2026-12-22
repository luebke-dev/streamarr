//! Server-defined jobs run under the configured container engine. The
//! coordinator never executes a media tool, including for capability checks.
mod docker;
mod kubernetes;
mod result;

use super::{files, gpu::Gpu};
use crate::runtime::Connection;
use anyhow::Context;
use anyhow::Result;
use async_trait::async_trait;
use axum::http::StatusCode;
use std::{fs::File, os::unix::fs::MetadataExt, path::Path, sync::Arc, time::Duration};
use tokio::sync::oneshot;
use uuid::Uuid;

const DEFAULT_IMAGE: &str = "lscr.io/linuxserver/ffmpeg:9.0.2-cli-ls93@sha256:81b3bce203e02a7f8b1e031de6f54ad8581293ac3d85fb27bc9edd97c17913db";
const TIME_LIMIT: u64 = 86400;
const SCRIPT: &str = include_str!("worker.sh");
pub(super) const LOG_BYTES: usize = 16384;

pub(super) struct Executor {
    backend: Box<dyn Backend>,
    runner_image: String,
}

#[async_trait]
trait Backend: Send + Sync {
    async fn run(&self, work: &Work, ready: Option<oneshot::Sender<()>>) -> Result<bool>;
    async fn remove(&self, name: &str) -> Result<()>;
}

pub(super) struct Source {
    path: String,
    // Pin the original inode until the worker has opened it as well.
    file: File,
}

impl Source {
    pub fn open(path: String) -> Result<Self, StatusCode> {
        let file = files::open_input(Path::new(&path), false)?;
        Ok(Self { path, file })
    }
}

/// A short analysis returns bytes. Streaming jobs only retain an error tail.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Capture {
    Stdout,
    Stderr,
    Log,
}

pub(super) struct Work {
    id: String,
    witness: String,
    image: String,
    command: Vec<String>,
    source: Option<Source>,
    gpu: Option<Gpu>,
    sprites: bool,
    capture: Capture,
    timeout: Duration,
}

impl Work {
    fn new(tool: &str, args: Vec<String>, capture: Capture, limit: u64) -> Self {
        let mut command = vec![tool.into()];
        command.extend(args);
        Self {
            witness: String::new(),
            id: Uuid::new_v4().simple().to_string(),
            image: DEFAULT_IMAGE.into(),
            command,
            source: None,
            gpu: None,
            sprites: false,
            capture,
            timeout: Duration::from_secs(limit),
        }
    }

    pub fn analysis(
        tool: &'static str,
        args: Vec<String>,
        source: Source,
        capture: Capture,
        limit: u64,
    ) -> Self {
        let mut work = Self::new(tool, args, capture, limit);
        work.source = Some(source);
        work
    }

    pub fn codecs(gpu: &Gpu, args: Vec<String>) -> Self {
        let mut work = Self::new("codecs", args, Capture::Stdout, 75);
        work.gpu = Some(gpu.clone());
        work
    }

    pub fn video(
        source: Source,
        args: Vec<String>,
        gpu: Option<Gpu>,
        image: Option<&str>,
        sprites: bool,
    ) -> Result<Self, StatusCode> {
        let mut work = Self::new("ffmpeg", args, Capture::Log, TIME_LIMIT);
        if let Some(value) = image.filter(|s| !s.is_empty()) {
            if !image_allowed(value) {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            work.image = value.into();
        }
        work.source = Some(source);
        work.gpu = gpu;
        work.sprites = sprites;
        Ok(work)
    }

    pub fn id(&self) -> &str {
        &self.id
    }

    fn name(&self) -> String {
        format!("streamarr-media-{}", self.id)
    }

    /// The shell program is constant. File names, identifiers and recipes
    /// are passed only as positional arguments, never interpolated into it.
    fn argv(&self) -> Result<Vec<String>> {
        let (input, inode) = if let Some(source) = &self.source {
            (
                source.path.clone(),
                source.file.metadata()?.ino().to_string(),
            )
        } else {
            Default::default()
        };
        let capture = match self.capture {
            Capture::Stdout => "stdout",
            Capture::Stderr => "stderr",
            Capture::Log => "log",
        };
        let mut args = vec![
            "/bin/bash".into(),
            "-ec".into(),
            SCRIPT.into(),
            "streamarr-media".into(),
            self.id.clone(),
            self.witness.clone(),
            input,
            inode,
            capture.into(),
        ];
        args.extend_from_slice(&self.command);
        Ok(args)
    }

    // A library can be one volume or a set of independently mounted subtrees.
    // Forward only the most specific declared source, never its siblings.
    fn mounts<'a>(&self, available: impl Iterator<Item = &'a str>) -> Result<Vec<&'a str>> {
        let granted: Vec<_> = available.filter(|p| self.needs(p)).collect();
        let mut selected = Vec::new();
        for path in ["/temp", "/cache"] {
            if self.needs(path) {
                anyhow::ensure!(granted.contains(&path), "Missing {path} media mount");
                selected.push(path);
            }
        }
        if self.source.is_some() {
            let mount = granted
                .into_iter()
                .filter(|p| read_only(p))
                .max_by_key(|p| Path::new(p).components().count())
                .context("Missing media mount for the source file")?;
            selected.push(mount);
        }
        Ok(selected)
    }

    fn needs(&self, mount: &str) -> bool {
        match mount {
            "/temp" => true,
            "/cache" => self.sprites,
            _ => {
                read_only(mount)
                    && self
                        .source
                        .as_ref()
                        .is_some_and(|s| Path::new(&s.path).starts_with(mount))
            }
        }
    }
}

fn media_root(mount: &str) -> bool {
    read_only(mount) || matches!(mount, "/temp" | "/cache")
}

fn read_only(mount: &str) -> bool {
    files::INPUTS.contains(&mount) || files::input_path(Path::new(mount))
}

fn image_allowed(image: &str) -> bool {
    if crate::runtime::launch::validate_docker_image(image).is_err() {
        return false;
    }
    let repo = if let Some((repo, digest)) = image.split_once('@') {
        if !digest.strip_prefix("sha256:").is_some_and(|sha| {
            sha.len() == 64
                && sha
                    .bytes()
                    .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        }) {
            return false;
        }
        repo
    } else {
        image
    };
    const NAME: &str = "lscr.io/linuxserver/ffmpeg";
    if repo == NAME {
        return true;
    }
    repo.strip_prefix(NAME)
        .and_then(|suffix| suffix.strip_prefix(':'))
        .is_some_and(|tag| {
            (1..=128).contains(&tag.len())
                && !tag.starts_with(['.', '-'])
                && tag
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-'))
        })
}

impl Executor {
    pub async fn connect(connection: Connection) -> Result<Arc<Self>> {
        let (backend, runner_image): (Box<dyn Backend>, String) = match connection {
            Connection::Docker(client) => {
                let (backend, image) = docker::DockerJobs::discover(client).await?;
                (Box::new(backend), image)
            }
            Connection::Kubernetes(client) => {
                let (backend, image) = kubernetes::KubernetesJobs::discover(client).await?;
                (Box::new(backend), image)
            }
        };
        Ok(Arc::new(Self {
            backend,
            runner_image,
        }))
    }

    pub async fn encoders(self: &Arc<Self>) -> Result<Vec<u8>, StatusCode> {
        self.capture(Work::new(
            "ffmpeg",
            vec!["-hide_banner".into(), "-encoders".into()],
            Capture::Stdout,
            180,
        ))
        .await
    }

    pub async fn capture(self: &Arc<Self>, work: Work) -> Result<Vec<u8>, StatusCode> {
        let executor = self.clone();
        let (_guard, cancel) = oneshot::channel();
        // Keep cleanup alive if an HTTP client leaves before the analysis ends.
        tokio::spawn(async move {
            let (ok, data) = executor.execute(work, cancel, None).await?;
            ok.then_some(data).ok_or(StatusCode::UNPROCESSABLE_ENTITY)
        })
        .await
        .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)?
    }

    pub async fn launch(
        &self,
        mut work: Work,
        witness: String,
        cancel: oneshot::Receiver<()>,
        ready: oneshot::Sender<()>,
    ) -> Result<(bool, String)> {
        work.witness = witness;
        let (ok, bytes) = self
            .execute(work, cancel, Some(ready))
            .await
            .map_err(|status| anyhow::anyhow!("Container job returned {status}"))?;
        Ok((ok, String::from_utf8_lossy(&bytes).into_owned()))
    }

    async fn execute(
        &self,
        mut work: Work,
        cancel: oneshot::Receiver<()>,
        ready: Option<oneshot::Sender<()>>,
    ) -> Result<(bool, Vec<u8>), StatusCode> {
        if work.command[0] == "fpcalc" {
            // The generic FFmpeg image lacks fpcalc. Reuse the trusted service
            // image with only its fingerprint tool and the same job sandbox.
            work.image.clone_from(&self.runner_image);
        }
        let name = work.name();
        let output = result::Output::create(&work.id).map_err(unavailable)?;
        let result = tokio::select! {
            _ = cancel => Ok(false),
            _ = tokio::time::sleep(work.timeout) => Err(StatusCode::GATEWAY_TIMEOUT),
            code = self.backend.run(&work, ready) => code.map_err(unavailable),
        };
        // Always remove by the server-generated name. The daemon may have
        // accepted a create request even if its acknowledgement was lost.
        if let Err(e) = self.backend.remove(&name).await {
            log::warn!("Failed to clean up {name}: {e}");
        }
        let ok = result?;
        let data = output.read(work.capture).await?;
        Ok((ok, data))
    }
}

fn unavailable(error: impl std::fmt::Display) -> StatusCode {
    log::warn!("Media worker unavailable: {error}");
    StatusCode::SERVICE_UNAVAILABLE
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn repository_is_pinned_before_pulling() {
        assert!(image_allowed(DEFAULT_IMAGE));
        assert!(DEFAULT_IMAGE.contains("@sha256:"));
        for bad in [
            ":",
            ":bad:tag",
            ":bad..tag",
            "@sha256:123",
            "@other:123",
            ":.hidden",
            ":bad/name",
        ] {
            assert!(!image_allowed(&format!("lscr.io/linuxserver/ffmpeg{bad}")));
        }
        assert!(image_allowed("lscr.io/linuxserver/ffmpeg:8.0"));
        assert!(!image_allowed("lscr.io/linuxserver/ffmpeg-other:latest"));
        assert!(!image_allowed("other.example.org/ffmpeg"));
        assert!(!image_allowed(
            "lscr.io/linuxserver/ffmpeg:latest --privileged"
        ));
    }

    #[test]
    fn workers_use_only_the_deepest_configured_media_volume() {
        let mut work = Work::new("ffprobe", vec![], Capture::Stdout, 10);
        work.source = Some(Source {
            path: "/library/shows/series/episode.mkv".into(),
            file: File::open("/dev/null").unwrap(),
        });
        let mounts = |paths: &[&'static str]| work.mounts(paths.iter().copied());
        assert_eq!(
            mounts(&["/temp", "/library/movies", "/library/shows"]).unwrap(),
            ["/temp", "/library/shows"]
        );
        assert_eq!(
            mounts(&["/temp", "/library", "/library/shows", "/cache"]).unwrap(),
            ["/temp", "/library/shows"]
        );
        assert_eq!(
            mounts(&["/temp", "/library"]).unwrap(),
            ["/temp", "/library"]
        );
        assert!(mounts(&["/temp", "/library/show", "/library/shows2"]).is_err());
        assert!(mounts(&["/library/shows"]).is_err());
        assert!(read_only("/library/shows"));
        assert!(!read_only("/library/../keys"));
        assert!(!read_only("/library-other"));
    }

    #[test]
    fn media_mounts_never_include_credentials_or_game_state() {
        let mut work = Work::new("ffprobe", vec![], Capture::Stdout, 10);
        assert!(work.needs("/temp"));
        assert!(!work.needs("/library"));
        work.source = Some(Source {
            path: "/library/a $(echo movie).mkv".into(),
            file: File::open("/dev/null").unwrap(),
        });
        assert!(work.needs("/library"));
        assert!(!work.needs("/downloads"));
        assert!(!work.needs("/cache"));
        assert!(!work.needs("/state/lightrays"));
        assert!(!work.needs("/var/run/docker.sock"));
        assert!(!work.needs("/keys"));
        let argv = work.argv().unwrap();
        assert_eq!(argv[2], SCRIPT);
        assert_eq!(argv[6], "/library/a $(echo movie).mkv");
    }
}
