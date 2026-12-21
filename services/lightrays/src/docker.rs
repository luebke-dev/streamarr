//! Docker container runner for lightrays.
//!
//! Manages GOW (Games on Whales) application containers using the bollard
//! Docker API.

use crate::runtime::Runtime;

use anyhow::{Context, Result};
use async_trait::async_trait;
use bollard::container::{
    Config, CreateContainerOptions, ListContainersOptions, LogsOptions, RemoveContainerOptions,
    StatsOptions, StopContainerOptions,
};
use bollard::image::CreateImageOptions;
#[cfg(test)]
use bollard::models::EndpointSettings;
use bollard::models::{DeviceMapping, HostConfig};
use bollard::Docker;
use futures::StreamExt;
use std::collections::{HashMap, HashSet};

/// Reserved name prefix for every container Lightrays spawns
/// (`lightrays-<session_id>`). The reconciliation sweep only ever touches
/// containers whose name starts with this prefix, so co-located foreign
/// containers are never affected.
fn instance_prefix(instance: &str) -> anyhow::Result<String> {
    if instance.is_empty() {
        return Ok("lightrays-".into());
    }
    anyhow::ensure!(
        instance.len() <= 40
            && instance
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'-'),
        "Invalid LIGHTRAYS_INSTANCE"
    );
    // The legacy sweeper matches every name starting with lightrays-.
    Ok(format!("lr_{instance}_session-"))
}

static CONTAINER_PREFIX: std::sync::OnceLock<String> = std::sync::OnceLock::new();

pub fn configure_instance() -> anyhow::Result<()> {
    let instance = std::env::var("LIGHTRAYS_INSTANCE").unwrap_or_default();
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
}

/// Server-side container configuration resolved from an allowlisted runtime
/// profile. This must not contain raw host config supplied by a browser.
pub struct ContainerConfig {
    pub gpu: Option<crate::media::gpu::Gpu>,
    pub runner_limits: crate::launch::RunnerLimits,
    pub title: String,
    pub image: String,
    pub env: Vec<String>,
    pub devices: Vec<String>,
    pub mounts: Vec<String>,
    pub base_create_json: String,
    /// Optional stable identifier used to derive per-app persistent state
    /// (`apps_state/<owner>/<app_id>`). Falls back to `sanitize_title(title)`
    /// when unset. Callers use this to scope state per user (e.g.
    /// `<user_guid>-<game_guid>`) so concurrent users don't share
    /// `/home/retro` between sessions.
    pub app_id: Option<String>,
    /// Authenticated owner subject. The persistent state directory is
    /// namespaced under this so user A can never mount user B's
    /// `/home/retro` by guessing an `app_id`/title (S-M1).
    pub owner_sub: String,
}

/// Information needed by the Docker runner to set up a container.
pub struct ContainerSession {
    pub pad_devices: Vec<String>,
    pub session_id: String,
    pub width: u32,
    pub height: u32,
    pub fps: u32,
    pub wayland_display: Option<String>,
    pub xdg_runtime_dir: String,
    pub audio_sink: Option<String>,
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

/// Docker network a session container should join, or `None` for Docker's
/// default (`bridge`).
///
/// Remote-gamepad input (see [`crate::gamepad`]) is UDP from Lightrays to the
/// game container, so the two have to share a network. Lightrays cannot reach
/// a container on the plain `bridge` network from the compose network, so
/// sessions are attached to Lightrays' own network instead.
///
/// Resolution order:
/// 1. `LIGHTRAYS_SESSION_NETWORK`, an explicit override.
/// 2. Auto-detection: inspect our own container (the hostname is the short
///    container id under Docker) and reuse its network. This makes the
///    default compose deployment work with no extra configuration.
/// 3. `None`, meaning no network is pinned and Docker uses `bridge`.
///
/// Detection failure is not fatal: input simply will not arrive, which is the
/// status quo for any deployment that does not use the remote gamepad.
async fn session_network(docker: &Docker) -> Option<String> {
    if let Ok(name) = std::env::var("LIGHTRAYS_SESSION_NETWORK") {
        let name = name.trim().to_string();
        if !name.is_empty() {
            return Some(name);
        }
    }

    match inspect_self(docker).await {
        Ok(info) => {
            let networks = info.network_settings.and_then(|ns| ns.networks);
            let network = pick_session_network(networks.as_ref());
            match network {
                Some(ref n) => log::info!("Sessions will join Docker network '{n}'"),
                None => log::warn!(
                    "Could not determine a session network for this container; \
                     remote gamepad input will not reach the game container. \
                     Set LIGHTRAYS_SESSION_NETWORK to override."
                ),
            }
            network
        }
        Err(e) => {
            log::warn!(
                "Could not inspect own container to detect the session \
                 network ({e}); remote gamepad input may not arrive. \
                 Set LIGHTRAYS_SESSION_NETWORK to override."
            );
            None
        }
    }
}

/// Choose which of the container's networks a session should join.
///
/// `host` and `none` are Docker's special modes and are not joinable from
/// another container, so they are skipped. When several real networks exist
/// the alphabetically first is used: the choice only has to be stable, and
/// sorting keeps it deterministic across restarts instead of depending on
/// HashMap iteration order.
///
/// Returns `None` when there is nothing usable, which leaves Docker's own
/// default in place.
fn pick_session_network(
    networks: Option<&std::collections::HashMap<String, bollard::models::EndpointSettings>>,
) -> Option<String> {
    let mut names: Vec<&String> = networks?
        .keys()
        .filter(|n| n.as_str() != "host" && n.as_str() != "none")
        .collect();
    names.sort();
    names.first().map(|n| (*n).clone())
}

impl DockerRunner {
    pub fn new() -> Result<Self> {
        Ok(Self {
            docker: Self::connect()?,
        })
    }

    pub(crate) fn connect() -> Result<Docker> {
        let socket = std::env::var("LIGHTRAYS_DOCKER_SOCKET")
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
    pub async fn start_container(
        &self,
        app: &ContainerConfig,
        session: &ContainerSession,
    ) -> Result<String> {
        let container_name = format!("{}{}", container_prefix(), session.session_id);

        log::info!(
            "Starting container: {} (image: {})",
            container_name,
            app.image
        );

        // Resolve host/container paths. Each session gets its own
        // subdirectory under the base runtime dir so the container's own
        // sockets (sway-ipc, gamescope-*) stay private and can't be reaped by
        // or collide with other sessions. `provision_session_socket_dir`
        // hard-links the shared compositor/pulse sockets into it beforehand.
        let host_xdg_base = std::env::var("LIGHTRAYS_HOST_XDG_RUNTIME_DIR")
            .unwrap_or_else(|_| session.xdg_runtime_dir.clone());
        let host_xdg = format!(
            "{}/{SESSION_DIR}/{}",
            host_xdg_base.trim_end_matches('/'),
            session.session_id
        );
        let host_state_dir = std::env::var("LIGHTRAYS_HOST_STATE_DIR").unwrap_or_else(|_| {
            std::env::var("LIGHTRAYS_STATE_DIR").unwrap_or_else(|_| "/etc/lightrays".to_string())
        });
        let container_xdg = "/tmp/sockets";

        // Per-app state key — caller-supplied `app_id` takes precedence so
        // different users can run the same title without sharing
        // `/home/retro`. Falls back to the sanitized title for backwards
        // compatibility with clients that don't set app_id. The key is
        // additionally namespaced under the sanitized owner subject so a
        // user cannot mount another user's home by guessing app_id/title.
        let app_key = app
            .app_id
            .as_ref()
            .map(|s| sanitize_title(s))
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| sanitize_title(&app.title));
        let owner_key = {
            let k = sanitize_title(&app.owner_sub);
            if k.is_empty() {
                "anonymous".to_string()
            } else {
                k
            }
        };
        let mut host_app_state = format!("{}/apps_state/{}/{}", host_state_dir, owner_key, app_key);

        let local_state_dir =
            std::env::var("LIGHTRAYS_STATE_DIR").unwrap_or_else(|_| "/etc/lightrays".to_string());
        let local_app_state = format!("{}/apps_state/{}/{}", local_state_dir, owner_key, app_key);
        tokio::fs::create_dir_all(&local_app_state).await?;
        tokio::fs::create_dir_all(&session.xdg_runtime_dir).await?;

        // Clean stale X11 sockets from previous sessions to prevent
        // "X server already running on display :0" errors
        let x11_dir = format!("{}/.X11-unix", session.xdg_runtime_dir);
        if tokio::fs::metadata(&x11_dir).await.is_ok() {
            let _ = tokio::fs::remove_dir_all(&x11_dir).await;
            log::info!("Cleaned stale X11 socket directory: {}", x11_dir);
        }
        for i in 0..10 {
            let lock = format!("{}/.X{}-lock", session.xdg_runtime_dir, i);
            let _ = tokio::fs::remove_file(&lock).await;
        }

        let local = crate::local_apps::resolve(app)?;
        if let Some(profile) = &local {
            host_app_state.clone_from(&profile.home);
        }
        let extra = local.as_ref().map(|p| &p.binds).unwrap_or(&app.mounts);
        let env = build_container_env(app, session, container_xdg);
        let mut binds = build_volume_binds(&host_xdg, container_xdg, &host_app_state, extra);
        let mut mappings = app.devices.clone();
        if !session.pad_devices.is_empty() {
            binds.push(format!("{host_xdg}/udev:/run/udev:ro"));
            mappings.extend(session.pad_devices.iter().map(|p| format!("{p}:{p}:rw")));
        }
        let devices = build_device_mappings(&mappings, app.gpu.as_ref());
        let (cap_add, security_opt, device_cgroup_rules, ipc_mode) =
            parse_host_config_overrides(&app.base_create_json);

        log::debug!("Container '{}' binds: {:?}", container_name, binds);
        log::debug!(
            "Container '{}' devices: {} entries",
            container_name,
            devices.len()
        );
        log::debug!(
            "Container '{}' cap_add: {:?}, security_opt: {:?}",
            container_name,
            cap_add,
            security_opt
        );

        // Ensure image is available
        self.ensure_image(&app.image).await?;

        // Serialize the check and start for private writable profiles.
        static START: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());
        let mut labels = HashMap::new();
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
                anyhow::ensure!(!busy && !legacy, "private application data in use");
            }
            labels.insert(key.to_string(), profile.group.clone());
            Some(guard)
        } else {
            None
        };

        // Remove stale container in the reserved lightrays namespace only.
        if let Err(e) = self
            .docker
            .remove_container(
                &container_name,
                Some(RemoveContainerOptions {
                    force: true,
                    ..Default::default()
                }),
            )
            .await
        {
            log::debug!(
                "Stale reserved container removal (expected if not present): {}",
                e
            );
        }

        // Per-session resource limits (S-H4). All opt-in via env; unset
        // leaves the field at Docker's default (unlimited).
        let (memory, nano_cpus, pids_limit) = session_limits(app.runner_limits);

        // Attach the session container to the same Docker network Lightrays
        // itself runs on, so the remote-gamepad UDP packets (see gamepad.rs)
        // can reach RetroArch. The default `bridge` network is isolated from
        // the compose network, so without this the game receives no input and
        // every session looks frozen.
        //
        // Explicit override wins; otherwise detect our own network so a
        // standard compose deployment needs no extra configuration.
        let network_name = session_network(&self.docker).await;

        // Create and start
        let host_config = HostConfig {
            device_requests: app
                .gpu
                .as_ref()
                .and_then(|g| g.request())
                .map(|request| vec![request]),
            network_mode: network_name.clone(),
            binds: Some(binds),
            devices: if devices.is_empty() {
                None
            } else {
                Some(devices)
            },
            cap_add: if cap_add.is_empty() {
                None
            } else {
                Some(cap_add)
            },
            security_opt: if security_opt.is_empty() {
                None
            } else {
                Some(security_opt)
            },
            device_cgroup_rules: if device_cgroup_rules.is_empty() {
                None
            } else {
                Some(device_cgroup_rules)
            },
            memory,
            nano_cpus,
            pids_limit,
            ipc_mode,
            ..Default::default()
        };

        let config = Config {
            labels: Some(labels),
            image: Some(app.image.clone()),
            env: Some(env),
            host_config: Some(host_config),
            ..Default::default()
        };

        self.docker
            .create_container(
                Some(CreateContainerOptions {
                    name: container_name.as_str(),
                    platform: None,
                }),
                config,
            )
            .await
            .map_err(|e| {
                log::error!("Docker create_container '{}' error: {e}", container_name);
                e
            })
            .context("Failed to create container")?;

        self.docker
            .start_container::<String>(&container_name, None)
            .await
            .context("Failed to start container")?;

        log::info!("Container started: {}", container_name);

        Ok(container_name)
    }

    /// Ensure a Docker image is available locally, pulling it if necessary.
    async fn ensure_image(&self, image: &str) -> Result<()> {
        if self.docker.inspect_image(image).await.is_ok() {
            return Ok(());
        }

        log::info!("Pulling image: {} (not found locally)", image);
        let (repo, tag) = if let Some((r, t)) = image.rsplit_once(':') {
            (r.to_string(), t.to_string())
        } else {
            (image.to_string(), "latest".to_string())
        };
        let options = CreateImageOptions {
            from_image: repo.as_str(),
            tag: tag.as_str(),
            ..Default::default()
        };
        let mut stream = self.docker.create_image(Some(options), None, None);
        while let Some(result) = stream.next().await {
            match result {
                Ok(info) => {
                    if let Some(status) = info.status {
                        log::debug!("Pull: {}", status);
                    }
                }
                Err(e) => {
                    log::error!("Failed to pull image '{}': {e}", image);
                    anyhow::bail!("Failed to pull image '{}': {e}", image);
                }
            }
        }
        log::info!("Image pulled successfully: {}", image);
        Ok(())
    }

    /// Wait for a container to exit and return its exit code.
    pub async fn wait_for_exit(&self, container_name: &str) -> i64 {
        let mut stream = self.docker.wait_container::<String>(container_name, None);
        if let Some(result) = stream.next().await {
            match result {
                Ok(r) => {
                    log::info!(
                        "Container {} exited with code {}",
                        container_name,
                        r.status_code
                    );
                    r.status_code
                }
                Err(e) => {
                    log::warn!(
                        "wait_container error for {}: {} (container may have been removed)",
                        container_name,
                        e
                    );
                    -1
                }
            }
        } else {
            log::warn!(
                "wait_container stream ended without result for {}",
                container_name
            );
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
        let mut lines = Vec::new();
        while let Some(Ok(chunk)) = stream.next().await {
            lines.push(chunk.to_string());
        }
        if lines.is_empty() {
            log::warn!("Container {} produced no logs", container_name);
        } else {
            log::warn!(
                "=== Last {} log lines from container {} ===",
                lines.len(),
                container_name
            );
            for line in &lines {
                log::warn!("  {}: {}", container_name, redact_log_line(line.trim_end()));
            }
            log::warn!("=== End container logs ===");
        }
    }

    /// Stop and remove a container.
    pub async fn stop_container(&self, container_name: &str) -> Result<()> {
        if let Err(e) = self
            .docker
            .stop_container(container_name, Some(StopContainerOptions { t: 10 }))
            .await
        {
            log::warn!(
                "Failed to stop container {}: {} (may already be stopped)",
                container_name,
                e
            );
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
            log::warn!("Failed to remove container {}: {}", container_name, e);
        }
        log::info!("Container stopped: {}", container_name);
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

    /// Stop and remove orphaned Lightrays containers.
    ///
    /// Lists every container (running or stopped) whose name matches the
    /// reserved [`CONTAINER_PREFIX`] and removes the ones that are *not* in
    /// `active`. `active` is the set of container names owned by live
    /// in-memory sessions. On a fresh start this set is empty, so every
    /// `lightrays-*` container left behind by a crashed previous process is
    /// reaped.
    ///
    /// `min_age_secs` protects against racing a concurrent launch: when
    /// greater than zero, containers created more recently than that are
    /// left alone (a container is created a fraction of a second before it
    /// is registered in the session map). Pass `0` at startup, where no
    /// launches can be in flight yet.
    ///
    /// Best-effort: a failure to list or remove is logged and swallowed so
    /// the caller (startup path or reaper) never aborts. Returns the number
    /// of orphaned containers removed.
    pub async fn sweep_orphan_containers(
        &self,
        active: &HashSet<String>,
        min_age_secs: i64,
    ) -> usize {
        let options = ListContainersOptions::<String> {
            all: true,
            ..Default::default()
        };
        let containers = match self.docker.list_containers(Some(options)).await {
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
            // in the reserved lightrays namespace.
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

            if active.contains(&name) {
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

            log::warn!("Orphan sweep: removing orphaned lightrays container {name}");
            let _ = self.stop_container(&name).await;
            removed += 1;
        }
        removed
    }
}

/// Snapshot of container resource usage.
#[derive(serde::Serialize)]
pub struct ContainerStats {
    /// CPU usage as a percentage (e.g. 25.3 means 25.3% of all cores).
    pub cpu_percent: f64,
    /// Memory currently used in bytes (excluding cache).
    pub mem_used: u64,
    /// Memory limit in bytes.
    pub mem_limit: u64,
}

#[async_trait]
impl Runtime for DockerRunner {
    fn docker_client(&self) -> Option<Docker> {
        Some(self.docker.clone())
    }

    async fn ping(&self) -> Result<()> {
        self.docker.ping().await.context("Docker ping failed")?;
        Ok(())
    }

    async fn start(&self, config: &ContainerConfig, session: &ContainerSession) -> Result<String> {
        self.start_container(config, session).await
    }

    async fn wait_for_exit(&self, name: &str) -> i64 {
        DockerRunner::wait_for_exit(self, name).await
    }

    async fn dump_logs(&self, name: &str, tail_lines: usize) {
        self.dump_container_logs(name, tail_lines).await;
    }

    async fn stop(&self, name: &str) -> Result<()> {
        self.stop_container(name).await
    }

    async fn stop_game(&self, name: &str, owner: &str, app: Option<&str>) -> Result<()> {
        self.stop(name).await?;
        let (Some(config), Some(app)) = (std::env::var_os("LIGHTRAYS_SAVE_CONFIG"), app) else {
            return Ok(());
        };
        if config.is_empty() || owner.is_empty() || app.is_empty() {
            return Ok(());
        }
        // stop_container is best effort. Never snapshot a still-running container.
        match self.docker.inspect_container(name, None).await {
            Err(bollard::errors::Error::DockerResponseServerError {
                status_code: 404, ..
            }) => {}
            Ok(_) => anyhow::bail!("workload still present, save backup skipped"),
            Err(e) => return Err(e.into()),
        }
        let mut command = tokio::process::Command::new("/usr/bin/python3");
        command
            .args(["-I", "/usr/local/lib/lightrays_saves.py", "backup"])
            .arg(config)
            .args(["--", owner, app])
            .kill_on_drop(true);
        match tokio::time::timeout(std::time::Duration::from_secs(60), command.status()).await {
            Ok(Ok(status)) if status.success() => {}
            result => log::error!("Game save backup failed for {}: {:?}", name, result),
        }
        Ok(())
    }

    async fn stats(&self, name: &str) -> Result<ContainerStats> {
        self.get_container_stats(name).await
    }

    async fn exec(&self, name: &str, cmd: Vec<String>, env: Vec<String>) -> Result<()> {
        use bollard::exec::{CreateExecOptions, StartExecResults};
        let exec = self
            .docker
            .create_exec(
                name,
                CreateExecOptions {
                    cmd: Some(cmd),
                    env: if env.is_empty() { None } else { Some(env) },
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

    async fn reconcile_orphans(&self, active: &HashSet<String>, min_age_secs: i64) -> usize {
        self.sweep_orphan_containers(active, min_age_secs).await
    }
}

/// Sanitize a title for use as a filesystem directory name.
pub(crate) fn sanitize_title(title: &str) -> String {
    title
        .chars()
        .map(|c| {
            if c.is_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect()
}

/// Build the container environment variables map.
pub(crate) fn build_container_env(
    app: &ContainerConfig,
    session: &ContainerSession,
    container_xdg: &str,
) -> Vec<String> {
    let mut environment: HashMap<String, String> = HashMap::new();
    for item in &app.env {
        if let Some((k, v)) = item.split_once('=') {
            environment.insert(k.to_string(), v.to_string());
        }
    }

    if let Some(id) = app.gpu.as_ref().and_then(|g| g.nvidia_id()) {
        environment.insert("NVIDIA_VISIBLE_DEVICES".into(), id.to_owned());
        environment.insert("NVIDIA_DRIVER_CAPABILITIES".into(), "all".into());
    } else {
        environment.insert("NVIDIA_VISIBLE_DEVICES".into(), "void".into());
    }
    if let Some(render) = app.gpu.as_ref().and_then(|g| g.render.as_deref()) {
        environment.insert(
            "GOW_REQUIRED_DEVICES".into(),
            format!("{render} /dev/nvidia*"),
        );
    } else {
        environment.insert("GOW_REQUIRED_DEVICES".into(), String::new());
        environment.insert("LIBGL_ALWAYS_SOFTWARE".into(), "1".into());
    }
    environment.insert("XDG_RUNTIME_DIR".into(), container_xdg.into());
    environment.insert("PUID".into(), "1000".into());
    environment.insert("PGID".into(), "1000".into());

    if let Some(ref wl) = session.wayland_display {
        environment.insert("WAYLAND_DISPLAY".into(), wl.clone());
        environment.insert("REAL_WAYLAND_DISPLAY".into(), wl.clone());
    }

    environment.insert("GAMESCOPE_WIDTH".into(), session.width.to_string());
    environment.insert("GAMESCOPE_HEIGHT".into(), session.height.to_string());
    environment.insert("GAMESCOPE_REFRESH".into(), session.fps.to_string());

    environment
        .entry("DISPLAY".into())
        .or_insert_with(|| ":99".into());
    environment.insert(
        "RESOLUTION".into(),
        format!("{}x{}x24", session.width, session.height),
    );
    environment
        .entry("VNC_PORT".into())
        .or_insert_with(|| "5900".into());

    if let Some(ref audio_sink) = session.audio_sink {
        environment.insert("PULSE_SINK".into(), audio_sink.clone());
        environment.insert("PULSE_SOURCE".into(), format!("{}.monitor", audio_sink));
        let pulse_server = std::env::var("LIGHTRAYS_PULSE_SERVER").unwrap_or_default();
        if !pulse_server.is_empty() {
            environment.insert(
                "PULSE_SERVER".into(),
                format!("unix:{}/pulse/native", container_xdg),
            );
        }
    }

    environment
        .iter()
        .map(|(k, v)| format!("{k}={v}"))
        .collect()
}

fn redact_log_line(line: &str) -> String {
    let mut redacted = Vec::new();
    for token in line.split_whitespace() {
        let upper = token.to_ascii_uppercase();
        if upper.contains("PASSWORD=")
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

/// Build volume bind mount strings.
/// Subdirectory (under the base runtime dir) that holds each session's
/// isolated socket directory. Kept in sync between the mount path in
/// `start_container` and [`provision_session_socket_dir`].
const SESSION_DIR: &str = "sessions";

/// Provision an isolated socket directory for a session under the base
/// runtime dir. The container mounts only this directory as its
/// `XDG_RUNTIME_DIR`, so its own sockets stay private; the compositor's
/// Wayland socket and the shared PulseAudio socket are hard-linked in — they
/// live in the base because `waylanddisplaysrc`/PulseAudio write there and
/// can't be redirected per session, and a hard link lets the isolated
/// container still reach them (verified: connecting through a hard link to a
/// unix socket works). `base` is Lightrays' own view of the runtime dir,
/// which maps to the same host directory the mount uses, so links created
/// here are visible to the mounted container.
pub fn provision_session_socket_dir(
    base: &str,
    session_id: &str,
    wayland_display: Option<&str>,
) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let base = base.trim_end_matches('/');
    let dir = format!("{base}/{SESSION_DIR}/{session_id}");
    std::fs::create_dir_all(&dir)?;
    // Lightrays runs as root but the session container writes its own sockets
    // here as an unprivileged user, so the dir must be world-writable (it is
    // per-session and isolated, so this exposes nothing to other sessions).
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o777))?;
    if let Some(wl) = wayland_display {
        hard_link_socket(&format!("{base}/{wl}"), &format!("{dir}/{wl}"))?;
    }
    let pulse_src = format!("{base}/pulse/native");
    if std::path::Path::new(&pulse_src).exists() {
        let pulse_dir = format!("{dir}/pulse");
        std::fs::create_dir_all(&pulse_dir)?;
        std::fs::set_permissions(&pulse_dir, std::fs::Permissions::from_mode(0o777))?;
        hard_link_socket(&pulse_src, &format!("{dir}/pulse/native"))?;
    }
    Ok(())
}

fn hard_link_socket(src: &str, dst: &str) -> std::io::Result<()> {
    let _ = std::fs::remove_file(dst);
    std::fs::hard_link(src, dst)
}

/// Remove a session's isolated socket directory (best-effort). The hard
/// links are just extra names for the base sockets, so unlinking them never
/// touches the live originals.
pub fn cleanup_session_socket_dir(base: &str, session_id: &str) {
    let dir = format!("{}/{SESSION_DIR}/{session_id}", base.trim_end_matches('/'));
    let _ = std::fs::remove_dir_all(&dir);
}

fn build_volume_binds(
    host_xdg: &str,
    container_xdg: &str,
    host_app_state: &str,
    extra_mounts: &[String],
) -> Vec<String> {
    let mut binds = vec![
        format!("{host_xdg}:{container_xdg}:rw"),
        format!("{host_app_state}:/home/retro:rw"),
    ];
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
    let mut devices: Vec<_> = user_devices
        .iter()
        .filter_map(|s| parse_device_mapping(s))
        .collect();
    let Some(node) = gpu.and_then(|g| g.render.as_deref()) else {
        return devices;
    };
    let mut paths = vec![node.to_owned()];
    if std::env::var("LIGHTRAYS_ALLOW_CARD_NODES")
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
    for path in paths {
        devices.push(DeviceMapping {
            path_on_host: Some(path.clone()),
            path_in_container: Some(path),
            cgroup_permissions: Some("rw".into()),
        });
    }
    devices
}

fn stricter(server: Option<i64>, profile: Option<i64>) -> Option<i64> {
    server.into_iter().chain(profile).min()
}

pub(crate) fn session_limits(
    limits: crate::launch::RunnerLimits,
) -> (Option<i64>, Option<i64>, Option<i64>) {
    let (memory, cpu, pids) = resource_limits();
    (
        stricter(memory, limits.memory_mb.map(|v| i64::from(v) * 1024 * 1024)),
        stricter(cpu, limits.cpu_millis.map(|v| i64::from(v) * 1_000_000)),
        pids,
    )
}

#[test]
fn runner_cannot_raise_host_limits() {
    assert_eq!(stricter(Some(2), Some(4)), Some(2));
    assert_eq!(stricter(Some(4), Some(2)), Some(2));
    assert_eq!(stricter(None, Some(4)), Some(4));
    assert_eq!(stricter(None, None), None);
}

/// Resolve optional per-session resource limits from the environment.
/// Returns `(memory_bytes, nano_cpus, pids_limit)` where a `None` leaves
/// Docker's default (unlimited). (S-H4)
pub(crate) fn resource_limits() -> (Option<i64>, Option<i64>, Option<i64>) {
    let memory = std::env::var("LIGHTRAYS_SESSION_MEMORY_MB")
        .ok()
        .and_then(|v| v.trim().parse::<i64>().ok())
        .filter(|&mb| mb > 0)
        .map(|mb| mb * 1024 * 1024);
    let nano_cpus = std::env::var("LIGHTRAYS_SESSION_CPUS")
        .ok()
        .and_then(|v| v.trim().parse::<f64>().ok())
        .filter(|&c| c > 0.0)
        .map(|c| (c * 1_000_000_000.0) as i64);
    let pids_limit = std::env::var("LIGHTRAYS_SESSION_PIDS_LIMIT")
        .ok()
        .and_then(|v| v.trim().parse::<i64>().ok())
        .filter(|&p| p > 0);
    (memory, nano_cpus, pids_limit)
}

/// Parse HostConfig overrides from base_create_json.
/// Returns (cap_add, security_opt, device_cgroup_rules, ipc_mode).
fn parse_host_config_overrides(
    base_create_json: &str,
) -> (Vec<String>, Vec<String>, Vec<String>, Option<String>) {
    let mut cap_add = Vec::new();
    let mut security_opt = Vec::new();
    let mut device_cgroup_rules = Vec::new();
    // S-H2: default to a private per-container IPC namespace. Only use host
    // IPC when an operator explicitly opts in with LIGHTRAYS_IPC_MODE=host
    // (or another value understood by Docker). `None` means private.
    let mut ipc_mode = match std::env::var("LIGHTRAYS_IPC_MODE") {
        Ok(v) if !v.trim().is_empty() && !v.eq_ignore_ascii_case("private") => {
            Some(v.trim().to_string())
        }
        _ => None,
    };

    if !base_create_json.is_empty() {
        if let Ok(bcj) = serde_json::from_str::<serde_json::Value>(base_create_json) {
            if let Some(hc) = bcj.get("HostConfig") {
                if let Some(caps) = hc.get("CapAdd").and_then(|v| v.as_array()) {
                    cap_add = caps
                        .iter()
                        .filter_map(|v| v.as_str().map(String::from))
                        .collect();
                }
                if let Some(secs) = hc.get("SecurityOpt").and_then(|v| v.as_array()) {
                    security_opt = secs
                        .iter()
                        .filter_map(|v| v.as_str().map(String::from))
                        .collect();
                }
                if let Some(rules) = hc.get("DeviceCgroupRules").and_then(|v| v.as_array()) {
                    device_cgroup_rules = rules
                        .iter()
                        .filter_map(|v| v.as_str().map(String::from))
                        .collect();
                }
                if let Some(ipc) = hc.get("IpcMode").and_then(|v| v.as_str()) {
                    ipc_mode = Some(ipc.to_string());
                }
            }
        } else {
            log::warn!("Failed to parse base_create_json");
        }
    }

    (cap_add, security_opt, device_cgroup_rules, ipc_mode)
}

fn parse_device_mapping(s: &str) -> Option<DeviceMapping> {
    let parts: Vec<&str> = s.split(':').collect();
    if parts.len() >= 2 {
        Some(DeviceMapping {
            path_on_host: Some(parts[0].to_string()),
            path_in_container: Some(parts[1].to_string()),
            cgroup_permissions: Some(parts.get(2).unwrap_or(&"rwm").to_string()),
        })
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
    fn sanitize_title_keeps_safe_chars() {
        assert_eq!(sanitize_title("User-1_Game.2"), "User-1_Game_2");
    }

    fn networks(names: &[&str]) -> std::collections::HashMap<String, EndpointSettings> {
        names
            .iter()
            .map(|n| {
                (
                    (*n).to_string(),
                    EndpointSettings {
                        ..Default::default()
                    },
                )
            })
            .collect()
    }

    #[test]
    fn picks_the_joinable_network() {
        let nets = networks(&["app_default"]);
        assert_eq!(
            pick_session_network(Some(&nets)).as_deref(),
            Some("app_default")
        );
    }

    #[test]
    fn skips_host_and_none_networks() {
        // `host` and `none` cannot be joined by another container, so a
        // session must never be pointed at them.
        let nets = networks(&["host", "none"]);
        assert_eq!(pick_session_network(Some(&nets)), None);
    }

    #[test]
    fn prefers_a_real_network_over_host_and_none() {
        let nets = networks(&["host", "app_default", "none"]);
        assert_eq!(
            pick_session_network(Some(&nets)).as_deref(),
            Some("app_default")
        );
    }

    #[test]
    fn multiple_networks_pick_deterministically() {
        // Deterministic so a restart cannot silently move sessions to a
        // different network.
        let a = networks(&["zeta", "alpha", "mid"]);
        let b = networks(&["mid", "zeta", "alpha"]);
        assert_eq!(pick_session_network(Some(&a)).as_deref(), Some("alpha"));
        assert_eq!(pick_session_network(Some(&b)).as_deref(), Some("alpha"));
    }

    #[test]
    fn no_networks_yields_none() {
        assert_eq!(pick_session_network(Some(&networks(&[]))), None);
        assert_eq!(pick_session_network(None), None);
    }
}
