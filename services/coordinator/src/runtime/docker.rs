//! Docker container runner for coordinator.
//!
//! Manages GOW (Games on Whales) application containers using the bollard
//! Docker API.

use super::installation::MountedBuild;
use super::sockets::session_socket_dir;
use super::workload::{
    build_container_env, session_limits, ContainerConfig, ContainerSession, ContainerStats,
};

use anyhow::{Context, Result};
use bollard::container::{
    Config, CreateContainerOptions, ListContainersOptions, LogsOptions, RemoveContainerOptions,
    StatsOptions, StopContainerOptions,
};
use bollard::image::CreateImageOptions;
use bollard::models::{DeviceMapping, DeviceRequest, HostConfig, SystemInfo};
use bollard::Docker;
use futures::StreamExt;
use std::collections::{HashMap, HashSet};

pub(crate) fn valid_digest(digest: &str) -> bool {
    digest.strip_prefix("sha256:").is_some_and(|sha| {
        sha.len() == 64
            && sha
                .bytes()
                .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
    })
}

// Docker accepts a tag or digest in the same API field. An empty field can
// pull every tag. A colon in a registry address or digest is not a tag.
fn pull_options(image: &str) -> Result<CreateImageOptions<'_, &str>> {
    let (name, digest) = match image.split_once('@') {
        Some((name, digest)) if valid_digest(digest) => (name, Some(digest)),
        Some(_) => anyhow::bail!("Invalid image digest"),
        None => (image, None),
    };
    let (from_image, tag) = name
        .rsplit_once(':')
        .filter(|(_, suffix)| !suffix.contains('/'))
        .unwrap_or((name, "latest"));
    let tag = digest.unwrap_or(tag);
    anyhow::ensure!(
        !from_image.is_empty() && !tag.is_empty(),
        "Missing image reference"
    );
    Ok(CreateImageOptions {
        from_image,
        tag,
        ..Default::default()
    })
}

/// Only a missing image may trigger a pull. In particular, keep the media
/// runner's own image ID local when invoking its fingerprinting tool.
pub(crate) async fn ensure_image(docker: &Docker, image: &str, allow_pull: bool) -> Result<()> {
    match docker.inspect_image(image).await {
        Ok(_) => return Ok(()),
        Err(bollard::errors::Error::DockerResponseServerError {
            status_code: 404, ..
        }) if allow_pull => (),
        Err(err) => return Err(err.into()),
    }
    let options = pull_options(image)?;
    log::info!("Pulling image: {image}");
    let mut events = docker.create_image(Some(options), None, None);
    while let Some(event) = events.next().await {
        if let Some(status) = event.context("Docker image pull failed")?.status {
            log::debug!("Pull: {status}");
        }
    }
    Ok(())
}

/// Names help administrators identify jobs. Ownership is verified by
/// instance label and immutable container ID, never by prefix alone.
const GAME_OWNER: &str = "io.streamarr.coordinator.game-owner";
const BUILD_LABEL: &str = "io.streamarr.coordinator.build";
// Serialize Docker's last marker check + creation against a cleanup inventory.
static BUILD_START: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

fn instance_prefix(instance: &str) -> anyhow::Result<String> {
    if instance.is_empty() {
        return Ok("coordinator-".into());
    }
    anyhow::ensure!(
        instance.len() <= 40
            && instance
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'-'),
        "Invalid COORDINATOR_INSTANCE"
    );
    Ok(format!("coordinator_{instance}_session-"))
}

static CONTAINER_PREFIX: std::sync::OnceLock<String> = std::sync::OnceLock::new();

pub fn configure_instance() -> anyhow::Result<()> {
    let instance = std::env::var("COORDINATOR_INSTANCE").unwrap_or_default();
    let prefix = instance_prefix(&instance)?;
    let _ = CONTAINER_PREFIX.set(prefix);
    Ok(())
}

fn container_prefix() -> &'static str {
    CONTAINER_PREFIX.get().expect("instance configured")
}

#[test]
fn separate_instance_namespaces() {
    let prefix = instance_prefix("setup").unwrap();
    assert!(!prefix.starts_with(&instance_prefix("").unwrap()));
    assert!(!instance_prefix("setup-2").unwrap().starts_with(&prefix));
    assert!(instance_prefix("bad/name").is_err());
}

// ─────────────────────────────────────────────────────────────────────────────
// Docker runner
// ─────────────────────────────────────────────────────────────────────────────

#[derive(Clone)]
pub struct DockerRunner {
    docker: Docker,
    owner: String,
}

/// In host network mode Docker may set HOSTNAME to the physical host.
/// Inspect only our own container and use the same result for games and HLS.
pub(crate) async fn inspect_self(
    docker: &Docker,
) -> Result<bollard::models::ContainerInspectResponse> {
    let name = std::env::var("HOSTNAME").unwrap_or_default();
    if !name.is_empty() {
        if let Ok(info) = docker.inspect_container(&name, None).await {
            return Ok(info);
        }
    }
    let entries = tokio::fs::read_to_string("/proc/self/mountinfo").await?;
    let id = entries
        .lines()
        .find_map(|s| {
            let mut fields = s.split_ascii_whitespace();
            let mount = fields.nth(3)?;
            if fields.next()? != "/etc/hostname" {
                return None;
            }
            let (prefix, tail) = mount.rsplit_once("/containers/")?;
            let ident = tail.strip_suffix("/hostname")?;
            (prefix.starts_with('/')
                && ident.len() == 64
                && ident.bytes().all(|c| c.is_ascii_hexdigit()))
            .then_some(ident)
        })
        .context("Cannot identify Docker container")?;
    Ok(docker.inspect_container(id, None).await?)
}

pub(crate) fn owner(info: &bollard::models::ContainerInspectResponse) -> Result<String> {
    let label = |key: &str| {
        info.config
            .as_ref()?
            .labels
            .as_ref()?
            .get(key)
            .map(String::as_str)
    };
    let instance = std::env::var("COORDINATOR_INSTANCE")
        .ok()
        .filter(|s| !s.is_empty());
    let identity = instance
        .as_deref()
        .or(info.name.as_deref())
        .or(info.id.as_deref())
        .context("No runner identity")?;
    Ok(format!(
        "{}:{}:{identity}",
        label("com.docker.compose.project").unwrap_or("standalone"),
        label("com.docker.compose.service").unwrap_or("coordinator-runtime")
    ))
}

/// Never target an unowned container, even after a name has been reused.
/// Resolve once, then use the immutable ID for every operation.
pub(crate) async fn owned_id(
    docker: &Docker,
    name: &str,
    label: &str,
    owner: &str,
) -> Result<Option<String>> {
    let info = match docker.inspect_container(name, None).await {
        Ok(info) => info,
        Err(bollard::errors::Error::DockerResponseServerError {
            status_code: 404, ..
        }) => return Ok(None),
        Err(e) => return Err(e.into()),
    };
    anyhow::ensure!(
        belongs(&info, name, label, owner),
        "Workload is not owned by this runtime"
    );
    Ok(Some(info.id.context("Missing workload ID")?))
}

fn belongs(
    info: &bollard::models::ContainerInspectResponse,
    name: &str,
    label: &str,
    owner: &str,
) -> bool {
    info.name.as_deref().and_then(|n| n.strip_prefix('/')) == Some(name)
        && info
            .config
            .as_ref()
            .and_then(|c| c.labels.as_ref())
            .and_then(|labels| labels.get(label))
            .is_some_and(|value| value == owner)
}

pub(super) fn validate_directory(path: &str) -> Result<()> {
    let path = std::path::Path::new(path);
    anyhow::ensure!(
        path.is_absolute() && path.canonicalize()? == path && path.is_dir(),
        "Untrusted workload directory"
    );
    Ok(())
}

impl DockerRunner {
    pub(super) fn new(docker: Docker, owner: String) -> Self {
        Self { docker, owner }
    }

    pub(super) async fn mounted_builds(&self) -> Result<Vec<MountedBuild>> {
        let _guard = BUILD_START.lock().await;
        self.build_inventory().await
    }

    async fn build_inventory(&self) -> Result<Vec<MountedBuild>> {
        let containers = self
            .docker
            .list_containers(Some(self.owned_games()))
            .await?;
        let mut rows = Vec::new();
        for c in containers {
            let Some(label) = c
                .labels
                .as_ref()
                .and_then(|l| l.get(BUILD_LABEL))
                .filter(|v| !v.is_empty())
            else {
                continue;
            };
            let row: MountedBuild = serde_json::from_str(label)?;
            super::sockets::check_session_id(&row.session_id)?;
            let name = format!("{}{}", container_prefix(), row.session_id);
            anyhow::ensure!(
                c.names
                    .iter()
                    .flatten()
                    .any(|n| n.trim_start_matches('/') == name),
                "Unexpected build lease"
            );
            rows.push(row);
        }
        Ok(rows)
    }

    fn owned_games(&self) -> ListContainersOptions<String> {
        ListContainersOptions {
            all: true,
            filters: HashMap::from([(
                "label".into(),
                vec![format!("{GAME_OWNER}={}", self.owner)],
            )]),
            ..Default::default()
        }
    }

    /// Called only after owned() resolved this session to an immutable container ID.
    pub(super) async fn test_ready(&self, id: &str) -> Result<bool> {
        use bollard::models::HealthStatusEnum;
        let info = self.docker.inspect_container(id, None).await?;
        Ok(info.state.is_some_and(|state| {
            state.running == Some(true)
                && state.health.and_then(|h| h.status) == Some(HealthStatusEnum::HEALTHY)
        }))
    }

    pub(super) async fn check_gone(&self, id: &str) -> Result<()> {
        super::sockets::check_session_id(id)?;
        let name = format!("{}{id}", container_prefix());
        anyhow::ensure!(
            self.owned(&name).await?.is_none(),
            "Workload has not exited"
        );
        Ok(())
    }

    pub(super) async fn owned(&self, name: &str) -> Result<Option<String>> {
        let session = name
            .strip_prefix(container_prefix())
            .context("Invalid game name")?;
        super::sockets::check_session_id(session)?;
        owned_id(&self.docker, name, GAME_OWNER, &self.owner).await
    }

    pub(crate) fn connect() -> Result<Docker> {
        let socket = std::env::var("COORDINATOR_DOCKER_SOCKET")
            .unwrap_or_else(|_| "/var/run/docker.sock".to_string());
        use std::os::unix::fs::FileTypeExt;
        // The client constructor alone does not ensure the socket is mounted.
        if !std::fs::metadata(&socket).is_ok_and(|m| m.file_type().is_socket()) {
            anyhow::bail!("Docker socket unavailable");
        }
        let docker = Docker::connect_with_unix(&socket, 120, bollard::API_DEFAULT_VERSION)
            .context("Failed to connect to Docker")?;
        Ok(docker)
    }

    /// Start an application container with Wayland, PulseAudio, and GPU passthrough.
    pub(super) async fn start_container(
        &self,
        app: &ContainerConfig,
        session: &ContainerSession,
        policy: &super::control::game::Policy,
    ) -> Result<super::Started> {
        let container_name = format!("{}{}", container_prefix(), session.session_id);

        log::info!("Starting game container");
        let valve = super::steam::requested(app, super::steam::permitted())?;

        let (mut image, runner_pin) = if let Some(build) = &app.build {
            let (id, pin) = build
                .resolve_runner(&self.docker, &app.image, valve)
                .await?;
            (id, Some(pin))
        } else {
            ensure_image(&self.docker, &app.image, true).await?;
            (app.image.clone(), None)
        };
        // Both socket links were created by the coordinator before this call.
        let host_xdg = session_socket_dir(&policy.sockets, &session.session_id);
        let host_state_dir = policy.state.as_str();
        let container_xdg = "/tmp/sockets";

        // A published build must run under the same restrictions as the
        // disposable profile that the administrator tested.
        let isolated = app.build.is_some();
        let mut home = game_home(app, host_state_dir).await?;
        let local = if let Some((source, _)) = home.as_mut() {
            let profile = if app.build.is_some() {
                None
            } else {
                crate::runtime::local_apps::resolve(app)?
            };
            if let Some(home) = profile.as_ref().and_then(|p| p.home.as_ref()) {
                anyhow::ensure!(!valve, "Unsupported external game profile");
                source.clone_from(home);
            }
            profile
        } else {
            None
        };
        if local.as_ref().is_some_and(|profile| profile.casc.is_some()) {
            image = super::installation::casc_runner(self.docker.inspect_image(&image).await?)?;
        }
        let extra = local.as_ref().map(|p| &p.binds).unwrap_or(&app.mounts);
        let mut env = build_container_env(app, session, container_xdg);
        if let Some(pin) = &runner_pin {
            env.push(format!("STREAMARR_BUILD_PIN={pin}"));
        }
        let mut binds = build_volume_binds(
            &host_xdg,
            container_xdg,
            home.as_ref().map(|(host, _)| host.as_str()),
            extra,
        );
        binds.extend(policy.package_binds(app)?);
        binds.extend(policy.build_binds(app)?);
        if let Some(source) = super::inventory::prepare(app, host_state_dir, false).await? {
            binds.push(format!("{source}:{}:rw", super::inventory::MOUNT));
        }

        if !session.pad_devices.is_empty() {
            binds.push(format!("{host_xdg}/udev:/run/udev:ro"));
        }
        let devices = build_device_mappings(&session.pad_devices, app.gpu.as_ref());
        log::debug!(
            "Game container has {} mounts and {} devices",
            binds.len(),
            devices.len()
        );

        // Serialize the check and start for private writable profiles.
        static START: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
        let mut labels = HashMap::from([(GAME_OWNER.into(), self.owner.clone())]);
        let _guard = if let Some(profile) = &local {
            let guard = START.lock().await;
            let key = "streamarr.private-group";
            for running in self
                .docker
                .list_containers(None::<ListContainersOptions<String>>)
                .await?
            {
                let busy = running.labels.as_ref().and_then(|l| l.get(key)) == Some(&profile.group);
                let legacy = running
                    .names
                    .iter()
                    .flatten()
                    .any(|name| name.starts_with("/Wolf") && !name.starts_with("/Wolf-UI_"));
                anyhow::ensure!(!busy && !legacy, super::local_apps::ProfileBusy);
            }
            labels.insert(key.to_string(), profile.group.clone());
            Some(guard)
        } else {
            None
        };

        // Docker rejects duplicate names. A conflicting workload must never
        // be removed or replaced just because it has the proposed name.

        // Per-session resource limits (S-H4). All opt-in via env; unset
        // leaves the field at Docker's default (unlimited).
        let (memory, nano_cpus, pids_limit) = session_limits(app.runner_limits);

        let network = if isolated {
            "none".into()
        } else {
            super::game_network::session_bridge(
                &self.docker,
                container_prefix(),
                app.needs_remote_gamepad(),
            )
            .await?
        };

        // Sibling containers do not inherit the Coordinator runtime. The driver's
        // Vulkan manifest can be missing with an NVIDIA device request alone.
        let request = app.gpu.as_ref().and_then(|gpu| gpu.request());
        let engine = if request.is_some() || valve {
            tokio::time::timeout(std::time::Duration::from_secs(2), self.docker.info())
                .await
                .ok()
                .and_then(Result::ok)
        } else {
            None
        };
        let mut host_config = HostConfig {
            network_mode: Some(network),
            binds: Some(binds),
            // No host directory or anonymous volume for an unregistered visitor.
            tmpfs: app.temporary().then(guest_tmpfs),
            group_add: device_groups(
                &devices,
                std::env::var("COORDINATOR_VIRTUAL_PAD_GID").ok().as_deref(),
            )?,
            devices: if devices.is_empty() {
                None
            } else {
                Some(devices)
            },
            memory,
            nano_cpus,
            pids_limit,
            ..game_sandbox(request, engine.as_ref())
        };

        if isolated {
            host_config.cap_drop = Some(vec!["ALL".into()]);
            host_config.memory = Some(
                memory
                    .unwrap_or(8 * 1024 * 1024 * 1024)
                    .min(16 * 1024 * 1024 * 1024),
            );
            host_config.nano_cpus = Some(nano_cpus.unwrap_or(4_000_000_000).min(8_000_000_000));
            host_config.pids_limit = Some(pids_limit.unwrap_or(512).min(1024));
        }
        if valve {
            super::steam::confine(&mut host_config, engine.as_ref())?;
        }
        let _start = if let Some(build) = &app.build {
            let guard = BUILD_START.lock().await;
            if build.private() {
                anyhow::ensure!(
                    !self
                        .build_inventory()
                        .await?
                        .iter()
                        .any(|r| r.build_attempt == build.attempt),
                    super::local_apps::ProfileBusy
                );
            }
            if let Some((folder, _)) = &home {
                anyhow::ensure!(!self.mounted(folder).await?, super::local_apps::ProfileBusy);
            }
            let lease = MountedBuild::from_workload(build, &session.session_id, &app.owner_sub);
            labels.insert(BUILD_LABEL.into(), serde_json::to_string(&lease)?);
            Some(guard)
        } else {
            // An image cannot declare its own build membership.
            labels.insert(BUILD_LABEL.into(), String::new());
            None
        };
        let config = Config {
            user: (isolated || valve).then(|| "1000:1000".into()),
            labels: Some(labels),
            image: Some(image),
            cmd: app.runner_args(),
            healthcheck: app
                .build
                .as_ref()
                .filter(|build| build.phase == super::installation::Phase::Test)
                .map(|_| bollard::models::HealthConfig {
                    test: Some(vec![
                        "CMD".into(),
                        "/usr/bin/test".into(),
                        "-f".into(),
                        "/tmp/streamarr-test-ready".into(),
                    ]),
                    interval: Some(2_000_000_000),
                    timeout: Some(2_000_000_000),
                    retries: Some(1),
                    ..Default::default()
                }),
            env: Some(env),
            host_config: Some(host_config),
            ..Default::default()
        };

        policy.check_resources(app, session)?;
        if let Some((_, local)) = home {
            validate_directory(&local)?;
        }
        let created = self
            .docker
            .create_container(
                Some(CreateContainerOptions {
                    name: container_name.as_str(),
                    platform: None,
                }),
                config,
            )
            .await
            .inspect_err(|e| {
                if let bollard::errors::Error::DockerResponseServerError { status_code, .. } = e {
                    log::error!("Docker rejected game container creation (HTTP {status_code})");
                } else {
                    log::error!("Could not create game container");
                }
            })
            .context("Failed to create container")?;

        if let Err(e) = self
            .docker
            .start_container::<String>(&created.id, None)
            .await
        {
            let _ = self.stop_container(&created.id).await;
            return Err(e).context("Failed to start container");
        }

        log::info!("Game container started");

        Ok(super::Started {
            name: container_name,
            runner_pin,
        })
    }

    /// Wait for a container to exit and return its exit code.
    pub async fn wait_for_exit(&self, container_name: &str) -> i64 {
        let mut stream = self.docker.wait_container::<String>(container_name, None);
        if let Some(result) = stream.next().await {
            match result {
                Ok(r) => {
                    log::info!("Game container exited with code {}", r.status_code);
                    r.status_code
                }
                Err(bollard::errors::Error::DockerContainerWaitError { code, .. }) => {
                    // Bollard reports a normal nonzero exit as a typed error.
                    log::warn!("Game container exited with code {code}");
                    code
                }
                Err(_) => {
                    log::warn!("Failed to wait for game container exit");
                    -1
                }
            }
        } else {
            log::warn!("Game container exit stream ended without a result");
            -1
        }
    }

    /// Capture and log the last N lines from a container's logs.
    pub async fn dump_container_logs(&self, container_name: &str, tail_lines: usize) {
        let options = LogsOptions::<String> {
            stdout: true,
            stderr: true,
            tail: tail_lines.to_string(),
            ..Default::default()
        };
        let mut stream = self.docker.logs(container_name, Some(options));
        while let Some(Ok(chunk)) = stream.next().await {
            for line in chunk.to_string().lines() {
                log::warn!("Game container: {}", redact_log_line(line));
            }
        }
    }

    /// Stop and remove a container.
    pub async fn stop_container(&self, container_name: &str) -> Result<()> {
        if self
            .docker
            .stop_container(container_name, Some(StopContainerOptions { t: 10 }))
            .await
            .is_err()
        {
            log::warn!("Failed to stop game container (may already be stopped)");
        }
        if let Err(e) = self
            .docker
            .remove_container(
                container_name,
                Some(RemoveContainerOptions {
                    force: true,
                    ..Default::default()
                }),
            )
            .await
        {
            if !matches!(
                e,
                bollard::errors::Error::DockerResponseServerError {
                    status_code: 404,
                    ..
                }
            ) {
                return Err(e).context("Failed to remove game container");
            }
        }
        log::info!("Game container stopped");
        Ok(())
    }

    /// Get a single stats snapshot for a container (CPU + memory).
    pub async fn get_container_stats(&self, container_name: &str) -> Result<ContainerStats> {
        let options = StatsOptions {
            stream: false, // single snapshot
            one_shot: true,
        };
        let mut stream = self.docker.stats(container_name, Some(options));

        if let Some(result) = stream.next().await {
            let stats = result.context("Failed to get container stats")?;

            // Memory
            let mem_usage = stats.memory_stats.usage.unwrap_or(0);
            let mem_limit = stats.memory_stats.limit.unwrap_or(0);
            // Subtract cache from usage for a more accurate "working set" value
            let cache = stats
                .memory_stats
                .stats
                .as_ref()
                .map(|s| match s {
                    bollard::container::MemoryStatsStats::V1(v1) => v1.cache,
                    bollard::container::MemoryStatsStats::V2(v2) => v2.inactive_file,
                })
                .unwrap_or(0);
            let mem_used = mem_usage.saturating_sub(cache);

            // CPU — delta calculation
            let cpu_delta = stats
                .cpu_stats
                .cpu_usage
                .total_usage
                .saturating_sub(stats.precpu_stats.cpu_usage.total_usage);
            let system_delta = stats
                .cpu_stats
                .system_cpu_usage
                .unwrap_or(0)
                .saturating_sub(stats.precpu_stats.system_cpu_usage.unwrap_or(0));
            let num_cpus = stats.cpu_stats.online_cpus.unwrap_or(1);

            let cpu_percent = if system_delta > 0 {
                (cpu_delta as f64 / system_delta as f64) * num_cpus as f64 * 100.0
            } else {
                0.0
            };

            Ok(ContainerStats {
                cpu_percent,
                mem_used,
                mem_limit,
            })
        } else {
            anyhow::bail!("No stats received for container {}", container_name)
        }
    }

    /// Stop and remove orphaned Coordinator containers.
    ///
    /// Only labelled games of this broker can be reclaimed, including
    /// after a simultaneous stop or a name conflict on a shared daemon.
    pub async fn sweep_orphan_containers(
        &self,
        active: &HashSet<String>,
        min_age_secs: i64,
    ) -> usize {
        let containers = match self.docker.list_containers(Some(self.owned_games())).await {
            Ok(c) => c,
            Err(e) => {
                log::warn!("Orphan sweep: failed to list containers: {e:#}");
                return 0;
            }
        };

        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs() as i64)
            .unwrap_or(0);

        let mut removed = 0;
        for c in containers {
            // Docker returns names with a leading '/'. Only consider names
            // in the reserved coordinator namespace.
            let name = match c.names.as_ref().and_then(|names| {
                names.iter().find_map(|n| {
                    let n = n.strip_prefix('/').unwrap_or(n);
                    if n.starts_with(container_prefix()) {
                        Some(n.to_string())
                    } else {
                        None
                    }
                })
            }) {
                Some(n) => n,
                None => continue,
            };

            let Some(id) = c.id else { continue };
            if c.labels.as_ref().and_then(|l| l.get(GAME_OWNER)) != Some(&self.owner)
                || active.contains(&name)
            {
                continue;
            }

            if min_age_secs > 0 {
                if let Some(created) = c.created {
                    let age = now.saturating_sub(created);
                    if age < min_age_secs {
                        log::debug!(
                            "Orphan sweep: skipping recently-created container {name} (age {age}s)"
                        );
                        continue;
                    }
                }
            }

            log::warn!("Orphan sweep: removing orphaned coordinator container {name}");
            if self.stop_container(&id).await.is_ok() {
                removed += 1;
            }
        }
        removed
    }
}

impl DockerRunner {
    pub(super) async fn mounted(&self, home: &str) -> Result<bool> {
        let containers = self
            .docker
            .list_containers(None::<ListContainersOptions<String>>)
            .await?;
        Ok(containers
            .into_iter()
            .flat_map(|c| c.mounts.unwrap_or_default())
            .any(|mount| {
                mount
                    .source
                    .as_deref()
                    .is_some_and(|source| std::path::Path::new(source).starts_with(home))
            }))
    }

    pub(super) async fn valve_apparmor(&self) -> bool {
        self.docker
            .info()
            .await
            .is_ok_and(|info| super::steam::supported(&info))
    }

    pub(super) async fn ping(&self) -> Result<()> {
        self.docker.ping().await.context("Docker ping failed")?;
        Ok(())
    }

    pub(super) async fn gamepad_address(&self, name: &str) -> Result<std::net::Ipv4Addr> {
        let session = self.docker.inspect_container(name, None).await?;
        let endpoints = session
            .network_settings
            .and_then(|ns| ns.networks)
            .unwrap_or_default();
        super::game_network::address(endpoints.values().filter_map(|e| e.ip_address.as_deref()))
    }

    /// The client specifies dimensions only. No shell text, environment
    /// or command vector crosses the control socket.
    pub(super) async fn resize(&self, name: &str, width: u32, height: u32) -> Result<()> {
        super::launch::check_size(width, height)
            .map_err(|_| anyhow::anyhow!("Invalid output size"))?;
        let script = format!(
            "for s in /tmp/sockets/sway.socket /tmp/sockets/sway-ipc.*.sock; do \
               SWAYSOCK=\"$s\" swaymsg -t get_version >/dev/null 2>&1 && \
               exec env SWAYSOCK=\"$s\" swaymsg output '*' resolution {width}x{height}; \
             done; exit 1"
        );
        use bollard::exec::{CreateExecOptions, StartExecResults};
        let exec = self
            .docker
            .create_exec(
                name,
                CreateExecOptions {
                    cmd: Some(vec!["sh".to_owned(), "-c".to_owned(), script]),
                    attach_stdout: Some(true),
                    attach_stderr: Some(true),
                    ..Default::default()
                },
            )
            .await
            .with_context(|| format!("create_exec on {name}"))?;
        // Start and drain the output so the command actually runs to
        // completion (a detached/undrained exec may never execute).
        if let StartExecResults::Attached { mut output, .. } = self
            .docker
            .start_exec(&exec.id, None)
            .await
            .with_context(|| format!("start_exec on {name}"))?
        {
            while output.next().await.is_some() {}
        }
        Ok(())
    }
}

pub(super) fn redact_log_line(line: &str) -> String {
    let mut redacted = Vec::new();
    for token in line.split_whitespace() {
        let upper = token.to_ascii_uppercase();
        if upper.contains("SESSION_ID=")
            || upper.contains("PASSWORD=")
            || upper.contains("TOKEN=")
            || upper.contains("SECRET=")
            || upper.contains("CREDENTIAL=")
            || upper.contains("API_KEY=")
        {
            if let Some((key, _)) = token.split_once('=') {
                redacted.push(format!("{key}=<redacted>"));
            } else {
                redacted.push("<redacted>".to_string());
            }
        } else {
            redacted.push(token.to_string());
        }
    }
    redacted.join(" ")
}

fn guest_tmpfs() -> HashMap<String, String> {
    HashMap::from([(
        "/home/retro".into(),
        "rw,nosuid,nodev,size=2g,mode=0700,uid=1000,gid=1000".into(),
    )])
}

async fn game_home(
    app: &ContainerConfig,
    host_state_dir: &str,
) -> Result<Option<(String, String)>> {
    let Some((owner_key, app_key)) = app.home() else {
        return Ok(None);
    };
    let host_app_state = format!("{}/apps_state/{}/{}", host_state_dir, owner_key, app_key);

    let local_state_dir =
        std::env::var("COORDINATOR_STATE_DIR").unwrap_or_else(|_| "/state/coordinator".to_string());
    let local_app_state = format!("{}/apps_state/{}/{}", local_state_dir, owner_key, app_key);
    let mut current = std::path::PathBuf::from(&local_state_dir);
    for (index, part) in ["apps_state", &owner_key, &app_key].iter().enumerate() {
        current.push(part);
        match tokio::fs::create_dir(&current).await {
            Ok(()) if index == 2 => init_new_home(&current)?,
            Err(e) if e.kind() != std::io::ErrorKind::AlreadyExists => return Err(e.into()),
            _ => {}
        }
        anyhow::ensure!(current.symlink_metadata()?.is_dir(), "Unsafe game home");
    }
    validate_directory(&local_app_state)?;

    Ok(Some((host_app_state, local_app_state)))
}

/// Only initialise a freshly created leaf. Never recursively change an
/// existing store installation or a home mounted by the operator.
fn init_new_home(path: &std::path::Path) -> Result<()> {
    use std::os::unix::fs::{fchown, OpenOptionsExt, PermissionsExt};
    let directory = std::fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_DIRECTORY | libc::O_NOFOLLOW)
        .open(path)?;
    directory.set_permissions(std::fs::Permissions::from_mode(0o700))?;
    fchown(&directory, Some(1000), Some(1000))?;
    Ok(())
}

fn build_volume_binds(
    host_xdg: &str,
    container_xdg: &str,
    host_app_state: Option<&str>,
    extra_mounts: &[String],
) -> Vec<String> {
    let mut binds = vec![format!("{host_xdg}:{container_xdg}:rw")];
    if let Some(home) = host_app_state {
        binds.push(format!("{home}:/home/retro:rw"));
    }
    for mount in extra_mounts {
        binds.push(mount.clone());
    }
    binds
}

/// Never expose the other host GPUs in a game container.
fn build_device_mappings(
    user_devices: &[String],
    gpu: Option<&crate::media::gpu::Gpu>,
) -> Vec<DeviceMapping> {
    let mut devices: Vec<_> = user_devices.iter().cloned().map(device_mapping).collect();
    let Some(node) = gpu.and_then(|g| g.render.as_deref()) else {
        return devices;
    };
    let mut paths = vec![node.to_owned()];
    if std::env::var("COORDINATOR_ALLOW_CARD_NODES")
        .is_ok_and(|v| v.eq_ignore_ascii_case("true") || v == "1")
    {
        let render = std::path::Path::new(node).file_name().unwrap_or_default();
        let sys = std::path::Path::new("/sys/class/drm")
            .join(render)
            .join("device/drm");
        for entry in std::fs::read_dir(sys).into_iter().flatten().flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name
                .strip_prefix("card")
                .is_some_and(|s| !s.is_empty() && s.bytes().all(|v| v.is_ascii_digit()))
            {
                let path = format!("/dev/dri/{name}");
                if std::fs::OpenOptions::new()
                    .read(true)
                    .write(true)
                    .open(&path)
                    .is_ok()
                {
                    paths.push(path);
                }
            }
        }
    }
    devices.extend(paths.into_iter().map(device_mapping));
    devices
}

/// The isolated runtime can stat its GPU nodes. Only the game container
/// sees the virtual input nodes. Their numeric group comes from the operator
/// on the Docker host. Policy::check_resources verifies each pad against the
/// session before container creation.
fn device_groups(devices: &[DeviceMapping], pad_gid: Option<&str>) -> Result<Option<Vec<String>>> {
    use std::os::unix::fs::{FileTypeExt, MetadataExt};
    let mut groups: std::collections::BTreeSet<_> = devices
        .iter()
        .filter_map(|d| d.path_on_host.as_ref())
        .filter_map(|path| std::fs::symlink_metadata(path).ok())
        .filter(|m| {
            m.file_type().is_char_device()
                && !matches!(m.gid(), 0 | 65534 | u32::MAX)
                && m.mode() & 0o006 != 0o006
        })
        .map(|m| m.gid().to_string())
        .collect();
    if devices.iter().any(|d| {
        d.path_on_host
            .as_deref()
            .is_some_and(|s| s.starts_with("/dev/input/"))
    }) {
        if let Some(value) = pad_gid.filter(|v| !v.is_empty()) {
            let gid = value
                .parse::<u32>()
                .context("COORDINATOR_VIRTUAL_PAD_GID must be a numeric host group")?;
            anyhow::ensure!(
                !matches!(gid, 0 | 65534 | u32::MAX),
                "Unsafe COORDINATOR_VIRTUAL_PAD_GID"
            );
            groups.insert(gid.to_string());
        } else {
            log::warn!("Virtual pad mapped without COORDINATOR_VIRTUAL_PAD_GID. Check the host input group if the runner cannot open the pad.");
        }
    }
    Ok((!groups.is_empty()).then(|| groups.into_iter().collect()))
}

fn device_mapping(path: String) -> DeviceMapping {
    DeviceMapping {
        path_on_host: Some(path.clone()),
        path_in_container: Some(path),
        cgroup_permissions: Some("rw".into()),
    }
}

/// The image may set up its own user and persistent home. Session input
/// devices are mapped individually by the runtime. Keep the engine's
/// default seccomp and AppArmor profiles and a private shared-memory area.
fn game_sandbox(request: Option<DeviceRequest>, engine: Option<&SystemInfo>) -> HostConfig {
    let nvidia = request.as_ref().and_then(|gpu| gpu.driver.as_deref()) == Some("nvidia");
    let has_runtime = engine
        .and_then(|info| info.runtimes.as_ref())
        .is_some_and(|runtimes| runtimes.contains_key("nvidia"));
    HostConfig {
        device_requests: request.map(|gpu| vec![gpu]),
        runtime: (nvidia && has_runtime).then(|| "nvidia".into()),
        privileged: Some(false),
        cap_drop: Some(vec!["NET_RAW".into(), "MKNOD".into()]),
        security_opt: Some(vec!["no-new-privileges".into()]),
        ipc_mode: Some("private".into()),
        shm_size: Some(1024 * 1024 * 1024),
        ..Default::default()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn both_identity_and_workload_type_must_match() {
        let mut info = bollard::models::ContainerInspectResponse {
            name: Some("/fixture".into()),
            ..Default::default()
        };
        info.config.get_or_insert_default().labels = Some(HashMap::from([(
            GAME_OWNER.into(),
            "project:runtime:a".into(),
        )]));
        assert!(belongs(&info, "fixture", GAME_OWNER, "project:runtime:a"));
        assert!(!belongs(&info, "fixture", GAME_OWNER, "project:runtime:b"));
        assert!(!belongs(
            &info,
            "fixture",
            "io.streamarr.coordinator.media-owner",
            "project:runtime:a"
        ));
        assert!(!belongs(
            &info,
            "different",
            GAME_OWNER,
            "project:runtime:a"
        ));
        info.config = None;
        assert!(!belongs(&info, "fixture", GAME_OWNER, "project:runtime:a"));
    }

    #[test]
    fn pull_one_tag_or_the_pinned_digest_including_registry_ports() {
        let sha = format!("sha256:{}", "a".repeat(64));
        let repo = "registry.example.org:5000/games/retro";
        for (reference, expected) in [
            (repo.to_owned(), "latest"),
            (format!("{repo}:main"), "main"),
            (format!("{repo}@{sha}"), sha.as_str()),
            (format!("{repo}:beta@{sha}"), sha.as_str()),
        ] {
            let options = pull_options(&reference).unwrap();
            assert_eq!(options.from_image, repo);
            assert_eq!(options.tag, expected);
        }
        assert!(pull_options("game:").is_err());
        assert!(pull_options("game@").is_err());
        assert!(pull_options("game:pinned@latest").is_err());
    }

    #[test]
    fn redacts_sensitive_log_tokens() {
        let line = "TOKEN=abc ok PASSWORD=secret API_KEY=123";
        let redacted = redact_log_line(line);
        assert!(redacted.contains("TOKEN=<redacted>"));
        assert!(redacted.contains("PASSWORD=<redacted>"));
        assert!(redacted.contains("API_KEY=<redacted>"));
        assert!(!redacted.contains("secret"));
    }

    #[test]
    fn runner_never_inherits_root_or_regular_file_groups() {
        assert!(device_groups(&[], Some("995")).unwrap().is_none());
        assert!(device_groups(
            &[
                device_mapping("/dev/null".into()),
                device_mapping("Cargo.toml".into())
            ],
            Some("995")
        )
        .unwrap()
        .is_none());
    }

    #[test]
    fn virtual_pad_group_only_applies_to_pad_sessions() {
        // The host nodes do not exist in the isolated runtime.
        let pads = [
            device_mapping("/dev/input/event98765".into()),
            device_mapping("/dev/input/js98765".into()),
        ];
        assert_eq!(
            device_groups(&pads, Some("987")).unwrap(),
            Some(vec!["987".into()])
        );
        for value in [None, Some("")] {
            assert!(device_groups(&pads, value).unwrap().is_none());
        }
        for value in ["0", "65534", "-1", "4294967295", "input", "42,43"] {
            assert!(device_groups(&pads, Some(value)).is_err());
        }
        let gpu = device_mapping("/dev/dri/renderD98765".into());
        assert!(device_groups(&[gpu], Some("987")).unwrap().is_none());
    }

    #[test]
    fn temporary_profiles_never_mount_a_private_game_home() {
        let data = "/library:/rom:ro".to_string();
        let binds = build_volume_binds("/s", "/tmp/sockets", None, std::slice::from_ref(&data));
        assert_eq!(binds, ["/s:/tmp/sockets:rw", &data]);
        assert!(guest_tmpfs()["/home/retro"].contains("size="));
        assert!(guest_tmpfs()["/home/retro"].contains("uid=1000,gid=1000"));
        assert!(
            build_volume_binds("/s", "/tmp/sockets", Some("/private"), &[])
                .contains(&"/private:/home/retro:rw".to_string())
        );
    }

    #[test]
    fn sanitize_title_keeps_safe_chars() {
        assert_eq!(
            crate::runtime::workload::sanitize_title("User-1_Game.2"),
            "User-1_Game_2"
        );
    }

    #[test]
    fn game_sessions_keep_engine_isolation_and_explicit_device_access() {
        let sandbox = game_sandbox(None, None);
        assert_eq!(sandbox.privileged, Some(false));
        assert!(sandbox.cap_add.is_none());
        assert!(sandbox.device_cgroup_rules.is_none());
        assert!(sandbox.cap_drop.unwrap().contains(&"NET_RAW".to_string()));
        assert_eq!(sandbox.security_opt.unwrap(), ["no-new-privileges"]);
        assert_eq!(sandbox.ipc_mode.as_deref(), Some("private"));
    }

    #[test]
    fn nvidia_game_runtime_keeps_the_selected_device_and_respects_the_engine() {
        let mut card = crate::media::gpu::Gpu::new("NVIDIA", "gpu", "Test".into());
        card.nvidia_uuid = Some("GPU-abc1".into());
        let engine = SystemInfo {
            runtimes: Some(HashMap::from([("nvidia".into(), Default::default())])),
            ..Default::default()
        };
        let host = game_sandbox(card.request(), Some(&engine));
        assert_eq!(host.runtime.as_deref(), Some("nvidia"));
        let requests = host.device_requests.unwrap();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].device_ids, Some(vec!["GPU-abc1".into()]));
        assert_eq!(host.privileged, Some(false));
        assert!(game_sandbox(None, Some(&engine)).runtime.is_none());
        let fallback = game_sandbox(card.request(), Some(&SystemInfo::default()));
        assert!(fallback.runtime.is_none());
        assert_eq!(fallback.device_requests, Some(requests));
    }
}
