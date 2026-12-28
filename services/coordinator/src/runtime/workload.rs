//! Shared game workload configuration, limits and environment.
use std::collections::HashMap;

/// Server-side container configuration resolved from an allowlisted runtime
/// profile. This must not contain raw host config supplied by a browser.
pub struct ContainerConfig {
    pub build: Option<super::installation::Build>,
    pub valve_apparmor: bool,
    pub gpu: Option<crate::media::gpu::Gpu>,
    pub runner_limits: crate::runtime::launch::RunnerLimits,
    pub title: String,
    pub image: String,
    pub env: Vec<String>,
    pub mounts: Vec<String>,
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

/// The colon is deliberate. Runners without temporary homes reject these IDs
/// instead of silently writing a visitor's saves into persistent storage.
pub(crate) fn guest_home(id: &str) -> bool {
    id.strip_prefix("guest:")
        .is_some_and(|nonce| nonce.len() == 32 && nonce.bytes().all(|c| c.is_ascii_hexdigit()))
}

impl ContainerConfig {
    /// Old images do not know this command. They must fail before touching a
    /// prefix rather than silently launching the Wine version in the image.
    pub(super) fn runner_args(&self) -> Option<Vec<String>> {
        self.env
            .iter()
            .any(|entry| entry.starts_with("STREAMARR_WINE_VERSION="))
            .then(|| vec!["wine-pinned".to_owned()])
    }

    pub fn temporary(&self) -> bool {
        self.app_id.as_deref().is_some_and(guest_home)
    }

    /// The same state layout applies on both runners. Temporary homes have no
    /// path on the host and cannot resolve a private launcher profile.
    pub fn home(&self) -> Option<(String, String)> {
        if self.temporary() {
            return None;
        }
        let app = self
            .app_id
            .as_deref()
            .map(sanitize_title)
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| sanitize_title(&self.title));
        let owner = sanitize_title(&self.owner_sub);
        Some((
            if owner.is_empty() {
                "anonymous".into()
            } else {
                owner
            },
            app,
        ))
    }

    pub fn needs_remote_gamepad(&self) -> bool {
        self.env.iter().any(|entry| entry.starts_with("RETRO_ROM="))
    }
}

/// Display, sound and input configuration shared by the game backends.
pub struct ContainerSession {
    pub pad_devices: Vec<String>,
    pub session_id: String,
    pub width: u32,
    pub height: u32,
    pub fps: u32,
    pub wayland_display: Option<String>,
    pub audio_sink: Option<String>,
}

/// Snapshot of container resource usage.
#[derive(serde::Serialize, serde::Deserialize)]
pub struct ContainerStats {
    /// CPU usage as a percentage (e.g. 25.3 means 25.3% of all cores).
    pub cpu_percent: f64,
    /// Memory currently used in bytes (excluding cache).
    pub mem_used: u64,
    /// Memory limit in bytes.
    pub mem_limit: u64,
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

    environment.retain(|key, _| !key.starts_with("STREAMARR_BUILD_"));
    if let Some(build) = &app.build {
        environment.insert(
            "STREAMARR_BUILD_TARGET".into(),
            format!("/streamarr/builds/{}", build.attempt),
        );
        environment.insert("STREAMARR_BUILD_STAMP".into(), build.stamp.clone());
        environment.insert(
            "STREAMARR_BUILD_INSTANCE".into(),
            session.session_id.clone(),
        );
        environment.insert(
            "STREAMARR_BUILD_PHASE".into(),
            match build.phase {
                super::installation::Phase::Setup => "setup",
                super::installation::Phase::Test => "test",
                super::installation::Phase::Play => "play",
            }
            .into(),
        );
    }
    if let Some(id) = app.gpu.as_ref().and_then(|g| g.nvidia_id()) {
        environment.insert("NVIDIA_VISIBLE_DEVICES".into(), id.to_owned());
        environment.insert("NVIDIA_DRIVER_CAPABILITIES".into(), "all".into());
    } else {
        environment.insert("NVIDIA_VISIBLE_DEVICES".into(), "void".into());
    }
    let mut devices = Vec::new();
    if let Some(render) = app.gpu.as_ref().and_then(|g| g.render.as_deref()) {
        devices.push(render);
    } else {
        environment.insert("LIBGL_ALWAYS_SOFTWARE".into(), "1".into());
    }
    if app.gpu.as_ref().is_some_and(|g| g.nvidia_id().is_some()) {
        // Only nodes for the UUID granted above exist inside the game.
        devices.push("/dev/nvidia*");
    }
    devices.extend(session.pad_devices.iter().map(String::as_str));
    environment.insert("GOW_REQUIRED_DEVICES".into(), devices.join(" "));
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

    environment.insert(
        "PULSE_SERVER".into(),
        format!("unix:{container_xdg}/pulse/native"),
    );
    if let Some(ref sink) = session.audio_sink {
        environment.insert("PULSE_SINK".into(), sink.clone());
        environment.insert("PULSE_SOURCE".into(), format!("{sink}.monitor"));
    }

    environment
        .iter()
        .map(|(k, v)| format!("{k}={v}"))
        .collect()
}

fn stricter(server: Option<i64>, profile: Option<i64>) -> Option<i64> {
    server.into_iter().chain(profile).min()
}

pub(crate) fn session_limits(
    limits: crate::runtime::launch::RunnerLimits,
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
/// the runtime default in effect.
pub(crate) fn resource_limits() -> (Option<i64>, Option<i64>, Option<i64>) {
    let memory = std::env::var("COORDINATOR_SESSION_MEMORY_MB")
        .ok()
        .and_then(|v| v.trim().parse::<i64>().ok())
        .filter(|&mb| mb > 0)
        .map(|mb| mb * 1024 * 1024);
    let nano_cpus = std::env::var("COORDINATOR_SESSION_CPUS")
        .ok()
        .and_then(|v| v.trim().parse::<f64>().ok())
        .filter(|&c| c > 0.0)
        .map(|c| (c * 1_000_000_000.0) as i64);
    let pids_limit = std::env::var("COORDINATOR_SESSION_PIDS_LIMIT")
        .ok()
        .and_then(|v| v.trim().parse::<i64>().ok())
        .filter(|&p| p > 0);
    (memory, nano_cpus, pids_limit)
}
