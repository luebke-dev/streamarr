//! Start a game after validating its profile, owner and requested limits.

use super::auth;
use super::metrics;
use super::state;
use crate::runtime::launch::{
    build_container_config, build_ice_servers, forbidden, validate_launch_request, LaunchRequest,
};
use crate::runtime::workload::ContainerSession;
use crate::server::state::{AppState, Session};
use crate::stream::pulse;
use crate::stream::StreamSession;

use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
    Json,
};
use std::sync::Arc;
use std::time::Instant;
use tokio::sync::Mutex;

fn profile_busy() -> (StatusCode, Json<serde_json::Value>) {
    (
        StatusCode::LOCKED,
        Json(serde_json::json!({"error": "game profile in use"})),
    )
}

// A launcher and games from the same store can share one writable home.
// Only a request for the same target may replace the owner's current session.
fn same_target(
    current: Option<&str>,
    requested: Option<&str>,
    current_title: &str,
    requested_title: &str,
) -> bool {
    match (current, requested) {
        (Some(existing), Some(next)) => existing == next,
        (None, None) => current_title == requested_title,
        _ => false,
    }
}

pub(super) async fn handle_launch(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(mut req): Json<LaunchRequest>,
) -> impl IntoResponse {
    let principal = match auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    ) {
        Ok(principal) => principal,
        Err(e) => return e.into_response(),
    };
    let choice = req
        .render_node
        .take()
        .or_else(|| std::env::var("COORDINATOR_RENDER_NODE").ok())
        .unwrap_or_else(|| "auto".into());
    let card = tokio::task::spawn_blocking(move || {
        let cards = crate::media::gpu::discover(std::path::Path::new("/"));
        crate::media::gpu::game_device(&choice, &cards)
    })
    .await;
    let card = match card {
        Ok(Ok(card)) => card,
        _ => {
            return crate::runtime::launch::bad_request("Selected GPU is unavailable")
                .into_response();
        }
    };
    req.render_node = Some(
        card.as_ref()
            .and_then(|g| g.render.clone())
            .unwrap_or_else(|| "software".into()),
    );
    let launch = match validate_launch_request(&req) {
        Ok(launch) => launch,
        Err(e) => return e.into_response(),
    };

    if let Some(build) = &launch.build {
        if state.config.jwt_secret.is_empty()
            || !principal.has_scope(&build.scope())
            || build.check_owner(&principal.subject).is_err()
            || state.config.runtime_backend != crate::config::RuntimeBackend::Docker
        {
            return forbidden("Managed installations require a signed Docker build grant")
                .into_response();
        }
    }

    if (req.runner_limits.is_some()
        || req.valve_apparmor
        || launch
            .app_env
            .keys()
            .any(|key| crate::runtime::packages::is_package_key(key)))
        && !principal.has_scope("coordinator:image")
        && !principal.has_scope("coordinator:admin")
    {
        return forbidden("Runner limits, packages and sandbox policy require a trusted launch")
            .into_response();
    }

    // S-C1: a `docker_image` runs inside a game container, so it is a
    // trusted capability and must additionally pass the registry allowlist.
    // The `coordinator:image` scope marks a caller that has already vetted the
    // image server-side — the streamarr backend mints it for every launch because
    // the image only ever comes from admin-managed container profiles / a
    // superuser-set per-game override, never from the end user. `coordinator:admin`
    // also satisfies it. A caller with neither (e.g. a compromised container
    // holding only a session's `coordinator:ws` ticket) gets a 403.
    if let Some(image) = launch.docker_image.as_deref() {
        if !principal.has_scope("coordinator:admin") && !principal.has_scope("coordinator:image") {
            return forbidden(
                "docker_image requires the coordinator:image or coordinator:admin scope",
            )
            .into_response();
        }
        if let Err(e) =
            crate::runtime::launch::validate_image_registry(image, &state.config.allowed_registries)
        {
            return e.into_response();
        }
    }

    // S-C1: app_mounts bind a host directory into the same managed
    // container, so — exactly like docker_image — they are a trusted,
    // admin-gated capability. A caller holding only a session's `coordinator:ws`
    // ticket (e.g. a compromised session container) must never be able to
    // mount a host path in, so require the same scope. The strict path/prefix
    // validation runs later in `build_container_config`.
    if !launch.app_mounts.is_empty()
        && !principal.has_scope("coordinator:admin")
        && !principal.has_scope("coordinator:image")
    {
        return forbidden("app_mounts requires the coordinator:image or coordinator:admin scope")
            .into_response();
    }

    let runner = state.config.runner.get();
    let mut container_config = match build_container_config(
        &runner,
        &state.config.allowed_mount_prefixes,
        &launch,
        &principal.subject,
    ) {
        Ok(config) => config,
        Err(e) => return e.into_response(),
    };

    if let Some(app) = &mut container_config {
        if state.runtime.is_none() {
            return (
                axum::http::StatusCode::SERVICE_UNAVAILABLE,
                "Game containers unavailable",
            )
                .into_response();
        }
        app.gpu = card;
    }

    let media_id = headers
        .get("x-streamarr-media-id")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| uuid::Uuid::parse_str(v).ok())
        .map(|v| v.to_string());

    // Reserve capacity before stopping a previous copy. A rejected relaunch
    // must not kill the existing game if a new limit is lower than current use.
    let (to_stop, slot) = {
        let sessions = state.sessions.lock().await;
        let mut to_stop = Vec::new();
        let mut other_owned = 0;
        for (sid, session) in sessions
            .iter()
            .filter(|(_, s)| s.owner_sub == principal.subject)
        {
            if session.app_id == launch.app_id
                && (launch.app_id.is_some() || session.title == launch.title)
            {
                if req.fresh
                    || !same_target(
                        session.media_id.as_deref(),
                        media_id.as_deref(),
                        &session.title,
                        &launch.title,
                    )
                {
                    return profile_busy().into_response();
                }
                to_stop.push(sid.clone());
            } else {
                other_owned += 1;
            }
        }
        let slot = match state.launches.reserve(
            &principal.subject,
            launch.app_id.as_deref(),
            &launch.title,
            (sessions.len() - to_stop.len(), other_owned),
            &runner,
        ) {
            Ok(slot) => slot,
            Err(error) => {
                return (
                    StatusCode::CONFLICT,
                    Json(serde_json::json!({"error": error})),
                )
                    .into_response();
            }
        };
        (to_stop, slot)
    };
    for sid in to_stop {
        log::info!("Stopping existing session {} before relaunch", sid);
        state::stop_session(&state, &sid).await;
    }

    let save_lease = if container_config.is_some()
        && state.config.runtime_backend == crate::config::RuntimeBackend::Docker
    {
        match super::saves::Lease::for_launch(&principal.subject, launch.app_id.as_deref()).await {
            Ok(lease) => lease,
            Err(error) if error.is::<crate::runtime::local_apps::ProfileBusy>() => {
                return profile_busy().into_response();
            }
            Err(_) => return StatusCode::SERVICE_UNAVAILABLE.into_response(),
        }
    } else {
        None
    };

    // Generate session ID (16 hex chars = 64 bits of entropy)
    let session_id = uuid::Uuid::new_v4().simple().to_string()[..16].to_string();

    let xdg_runtime =
        std::env::var("XDG_RUNTIME_DIR").unwrap_or_else(|_| "/tmp/coordinator-runtime".to_string());

    // Create StreamSession
    let stream = match StreamSession::new(
        xdg_runtime.clone(),
        launch.render_node.clone(),
        launch.width,
        launch.height,
        launch.fps,
    ) {
        Ok(s) => s,
        Err(e) => {
            metrics::LAUNCH_ERRORS_TOTAL
                .with_label_values(&["stream_init"])
                .inc();
            return (
                axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                Json(serde_json::json!({
                    "error": format!("StreamSession init: {e}")
                })),
            )
                .into_response();
        }
    };

    let mut wayland_display = None;
    let mut container_name = None;
    let mut runner_pin = None;
    let mut sockets = None;

    stream.configure_media(launch.packet_size, launch.audio_channels);
    // Start compositor if needed
    if launch.start_compositor {
        let stream_clone = stream.clone();
        let timer = metrics::LAUNCH_STAGE_DURATION_SECONDS
            .with_label_values(&["compositor"])
            .start_timer();
        let prefer_vulkan = runner.prefer_vulkan();
        match tokio::task::spawn_blocking(move || stream_clone.start_compositor(prefer_vulkan))
            .await
        {
            Ok(Ok(display)) => {
                timer.observe_duration();
                log::info!("Compositor started, WAYLAND_DISPLAY={}", display);
                wayland_display = Some(display);
            }
            Ok(Err(e)) => {
                timer.observe_duration();
                metrics::LAUNCH_ERRORS_TOTAL
                    .with_label_values(&["compositor"])
                    .inc();
                return (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({
                        "error": format!("Compositor failed: {e}")
                    })),
                )
                    .into_response();
            }
            Err(e) => {
                timer.observe_duration();
                metrics::LAUNCH_ERRORS_TOTAL
                    .with_label_values(&["compositor_task"])
                    .inc();
                return (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({ "error": format!("Task error: {e}") })),
                )
                    .into_response();
            }
        }
    }

    // A missing private server must never fall back to another session
    // or to the host's default PulseAudio server.
    let audio = if launch.start_audio {
        let _timer = metrics::LAUNCH_STAGE_DURATION_SECONDS
            .with_label_values(&["pulse"])
            .start_timer();
        match pulse::Audio::start(&xdg_runtime, &session_id, launch.audio_channels).await {
            Ok(audio) => Some(audio),
            Err(error) => {
                log::error!("Private session audio failed: {error:#}");
                metrics::LAUNCH_ERRORS_TOTAL
                    .with_label_values(&["pulse"])
                    .inc();
                stream.stop();
                return (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({"error":"Session audio unavailable"})),
                )
                    .into_response();
            }
        }
    } else {
        None
    };

    // Start the session workload if the runtime profile requires one.
    if let Some(container_config) = container_config {
        let runtime = match state.runtime.as_ref() {
            Some(r) => r.clone(),
            None => {
                stream.stop();
                return (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({"error": "Container runtime not available"})),
                )
                    .into_response();
            }
        };

        sockets = match crate::runtime::sockets::provision_session_socket_dir(
            &xdg_runtime,
            &session_id,
            wayland_display.as_deref(),
            audio.as_ref().map(pulse::Audio::socket).as_deref(),
        ) {
            Ok(dir) => Some(dir),
            Err(error) => {
                log::error!("Session socket setup failed: {error}");
                stream.stop();
                return (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({"error":"Session sockets unavailable"})),
                )
                    .into_response();
            }
        };

        let mut pad_devices = Vec::new();
        if std::env::var("COORDINATOR_VIRTUAL_PAD").as_deref() == Ok("1")
            && !container_config.needs_remote_gamepad()
        {
            let dir = std::path::PathBuf::from(crate::runtime::sockets::session_socket_dir(
                &xdg_runtime,
                &session_id,
            ));
            for _ in 0..launch.controllers {
                let dir = dir.clone();
                match tokio::task::spawn_blocking(move || {
                    crate::input::virtual_pad::Pad::create(&dir)
                })
                .await
                {
                    Ok(Ok((pad, nodes))) => {
                        stream.set_pad(pad);
                        pad_devices.extend(nodes);
                    }
                    Ok(Err(e)) => log::warn!("Virtual gamepad unavailable: {e}"),
                    Err(e) => log::warn!("Virtual gamepad task failed: {e}"),
                }
            }
        }
        let container_session = ContainerSession {
            pad_devices,
            session_id: session_id.clone(),
            width: launch.width,
            height: launch.height,
            fps: launch.fps,
            wayland_display: wayland_display.clone(),
            audio_sink: audio.as_ref().map(|a| a.sink.clone()),
        };

        let timer = metrics::LAUNCH_STAGE_DURATION_SECONDS
            .with_label_values(&["container"])
            .start_timer();
        match runtime
            .start(&container_config, &container_session, &req)
            .await
        {
            Ok(started) => {
                let name = started.name;
                runner_pin = started.runner_pin;
                timer.observe_duration();
                metrics::CONTAINERS_STARTED_TOTAL.inc();

                // All virtual pads use the user's deadzone. Only RetroArch
                // also listens for remote gamepad packets over UDP.
                let receiver = if container_config.needs_remote_gamepad() {
                    match runtime.gamepad_address(&name).await {
                        Ok(ip) => Some(ip.to_string()),
                        Err(e) => {
                            log::warn!("No remote gamepad endpoint for session {name}: {e}");
                            None
                        }
                    }
                } else {
                    None
                };
                let deadzone = container_config
                    .env
                    .iter()
                    .find_map(|e| e.strip_prefix("RETRO_ANALOG_DEADZONE="))
                    .and_then(|v| v.parse::<f64>().ok())
                    .unwrap_or(crate::stream::DEFAULT_GAMEPAD_DEADZONE);
                stream.configure_gamepad(receiver.as_deref(), deadzone, launch.controllers);

                container_name = Some(name);
            }
            Err(e) => {
                timer.observe_duration();
                log::error!("Game workload failed to start");
                metrics::LAUNCH_ERRORS_TOTAL
                    .with_label_values(&["container"])
                    .inc();
                stream.stop();
                if e.is::<crate::runtime::installation::IncompatibleRunner>() {
                    return (
                        axum::http::StatusCode::PRECONDITION_FAILED,
                        Json(serde_json::json!({"error":"runner_outdated"})),
                    )
                        .into_response();
                }
                if e.is::<crate::runtime::local_apps::ProfileBusy>() {
                    return profile_busy().into_response();
                }
                return (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({
                        "error": "Game workload failed to start"
                    })),
                )
                    .into_response();
            }
        }
    }

    // Store session
    let (container_dead_tx, container_dead_rx) = tokio::sync::watch::channel(None);

    let (errors, compositor_error) = tokio::sync::watch::channel(false);
    stream.set_error_sender(errors);
    let session = Arc::new(Session {
        setup: super::installation::Gate::from_build(launch.build.as_ref(), &session_id),
        managed_version: launch.build.as_ref().map(|build| build.attempt),
        save_lease: Mutex::new(save_lease),
        uses_sway: runner.gow_compositor == "sway",
        couch: principal.has_scope("coordinator:couch"),
        keyboard_layout: launch.keyboard_layout.clone(),
        twitch: Mutex::new(None),
        cloud_relay: Mutex::new(None),
        stream,
        title: launch.title.clone(),
        media_id,
        owner_sub: principal.subject.clone(),
        app_id: launch.app_id.clone(),
        container_name: container_name.clone(),
        bitrate_kbps: launch.bitrate_kbps,
        audio,
        sockets: Mutex::new(sockets),
        container_dead_rx,
        created_at: Instant::now(),
        peers: Default::default(),
        preview: Default::default(),
        snapshot: Default::default(),
        compositor_error,
        had_first_connect: std::sync::atomic::AtomicBool::new(false),
    });

    {
        let mut sessions = state.sessions.lock().await;
        sessions.insert(session_id.clone(), session);
        drop(slot);
    }

    // Spawn workload lifecycle monitor
    if let (Some(runtime), Some(ref cname)) = (state.runtime.clone(), &container_name) {
        let private_setup = launch.build.as_ref().is_some_and(|b| b.private());
        let name = cname.clone();
        let state_clone = state.clone();
        let sid = session_id.clone();
        let runtime_profile = launch.runtime_profile.clone();
        tokio::spawn(async move {
            let exit_code = runtime.wait_for_exit(&name).await;
            // Only act if the session still exists (i.e. wasn't already cleaned up)
            let session_exists = state_clone.sessions.lock().await.contains_key(&sid);
            if session_exists {
                log::warn!(
                    "Workload {} died (exit code {}) — notifying session {}",
                    name,
                    exit_code,
                    sid
                );
                metrics::CONTAINER_DEATHS_TOTAL
                    .with_label_values(&[&exit_code.to_string()])
                    .inc();
                metrics::CONTAINER_LAST_EXIT_CODE
                    .with_label_values(&[&runtime_profile])
                    .set(exit_code);
                // Check at exit so disabling diagnostics takes effect immediately.
                if !private_setup
                    && state_clone
                        .config
                        .runner
                        .get()
                        .dump_container_logs
                        .unwrap_or(false)
                {
                    runtime.dump_logs(&name, 80).await;
                }
                let _ = container_dead_tx.send(Some(exit_code));
                // Give the WebSocket handler a moment to send the notification
                tokio::time::sleep(tokio::time::Duration::from_secs(2)).await;
                state::stop_session(&state_clone, &sid).await;
            } else {
                log::debug!(
                    "Container {} exited (code {}) — session {} already cleaned up",
                    name,
                    exit_code,
                    sid
                );
            }
        });
    }

    metrics::SESSIONS_LAUNCHED_TOTAL.inc();
    metrics::SESSIONS_ACTIVE.inc();

    log::info!(
        "Game launched ({}x{}@{}fps)",
        launch.width,
        launch.height,
        launch.fps
    );

    let mut result = serde_json::json!({
        "session_id": session_id,
        "ws_url": format!("/api/coordinator-ws/{session_id}"),
        "ws_ticket": auth::create_ws_ticket(
            &state.config.jwt_secret,
            state.config.runner.get().ws_ticket_ttl_secs,
            &state.config.jwt_audience,
            &principal,
            &session_id,
        ),
        "streaming_port": state.config.streaming_port,
        "ice_servers": build_ice_servers(&state.config.runner.get()),
    });
    if let Some(pin) = runner_pin {
        result["runner_pin"] = pin.into();
    }
    Json(result).into_response()
}

#[cfg(test)]
mod tests {
    use super::same_target;

    #[test]
    fn shared_profile_does_not_replace_another_target() {
        assert!(!same_target(Some("game"), Some("store"), "Game", "Steam"));
        assert!(!same_target(Some("store"), Some("game"), "Steam", "Game"));
        assert!(!same_target(Some("a"), Some("b"), "Same", "Same"));
        assert!(!same_target(Some("game"), None, "Game", "Game"));
        assert!(!same_target(None, Some("store"), "Steam", "Steam"));
        assert!(!same_target(None, None, "Game", "Steam"));
        assert!(same_target(Some("game"), Some("game"), "Old", "New"));
        assert!(same_target(None, None, "Steam", "Steam"));
    }
}
