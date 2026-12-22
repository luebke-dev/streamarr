//! Shared game workload configuration, limits and environment.
use std::collections::HashMap;

/// Server-side container configuration resolved from an allowlisted runtime
/// profile. This must not contain raw host config supplied by a browser.
pub struct ContainerConfig {
    pub gpu: Option<crate::media::gpu::Gpu>,
    pub runner_limits: crate::runtime::launch::RunnerLimits,
    pub title: String,
    pub image: String,
    pub env: Vec<String>,
    pub devices: Vec<String>,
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

impl ContainerConfig {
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
    pub xdg_runtime_dir: String,
    pub audio_sink: Option<String>,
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
