//! HTTP + WebSocket signaling server for lightrays.
//!
//! Uses axum for HTTP routing and WebSocket support.

use crate::auth::{self, WsAuthQuery};
use crate::config::{RuntimeBackend, ServerConfig};
use crate::docker::{ContainerSession, DockerRunner};
use crate::launch::{
    build_container_config, build_ice_servers, forbidden, validate_launch_request, LaunchRequest,
};
use crate::metrics;
use crate::pulse;
use crate::runner_settings::{RunnerSettings, SaveFailure};
use crate::runtime::Runtime;
use crate::session_store::{self, AppState, Session};
use crate::stream::{SignalingMessage, StreamSession};

use anyhow::Result;
use axum::{
    extract::{
        ws::{Message, WebSocket, WebSocketUpgrade},
        Path, Query, State,
    },
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
    routing::{get, post, put},
    Json, Router,
};
use futures::{SinkExt, StreamExt};
use serde::Deserialize;
use std::collections::{HashMap, HashSet};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::Mutex;
use tower_http::cors::{AllowOrigin, CorsLayer};

// ─────────────────────────────────────────────────────────────────────────────
// Server entry point
// ─────────────────────────────────────────────────────────────────────────────

pub async fn run_server(config: ServerConfig) -> Result<()> {
    let api_port = config.api_port;
    let streaming_port = config.streaming_port;
    let metrics_port = config.metrics_port;

    let gaming = crate::games_enabled();
    let runtime: Option<Arc<dyn Runtime>> = match config.runtime_backend {
        _ if !gaming => None,
        RuntimeBackend::Docker => match DockerRunner::new() {
            Ok(d) => {
                log::info!("Container runtime: Docker");
                Some(Arc::new(d) as Arc<dyn Runtime>)
            }
            Err(e) => {
                log::warn!("Docker not available: {} — container runners disabled", e);
                None
            }
        },
        RuntimeBackend::Kubernetes => {
            match crate::k8s_runtime::KubernetesRunner::with_config(&config).await {
                Ok(k) => {
                    log::info!("Container runtime: Kubernetes");
                    Some(Arc::new(k) as Arc<dyn Runtime>)
                }
                Err(e) => {
                    log::warn!(
                        "Kubernetes not available: {} — container runners disabled",
                        e
                    );
                    None
                }
            }
        }
    };

    // ── Startup reconciliation ────────────────────────────────────────
    // Session state lives only in-memory, so after a hard crash / restart
    // the map starts empty and every `lightrays-*` container, PulseAudio
    // sink, and per-session resource left on the host is orphaned — the
    // idle reaper would never see them. Sweep them before we start
    // accepting launches. This runs while nothing can be in flight yet, so
    // an empty active set with a zero min-age is safe. All errors are
    // logged and swallowed so a sweep failure never blocks startup.
    let empty_active: HashSet<String> = HashSet::new();
    if let Some(runtime) = runtime.as_ref() {
        let removed = runtime.reconcile_orphans(&empty_active, 0).await;
        if removed > 0 {
            log::warn!("Startup reconciliation removed {removed} orphaned lightrays container(s)");
        }
    }
    if gaming {
        let orphan_sinks = pulse::reconcile_orphans(&empty_active).await;
        if orphan_sinks > 0 {
            log::warn!(
                "Startup reconciliation unloaded {orphan_sinks} orphaned PulseAudio sink(s)"
            );
        }
    }

    // Build CORS layer from config
    let cors = build_cors_layer(&config.cors_origins);
    log::info!("CORS origins: {:?}", config.cors_origins);
    if config.cors_origins.iter().any(|o| o == "*") {
        log::warn!(
            "CORS is set to allow ALL origins (*). \
             Set LIGHTRAYS_CORS_ORIGINS to specific origins in production."
        );
    }

    if config.jwt_secret.is_empty() {
        log::warn!("JWT auth DISABLED (LIGHTRAYS_AUTH_DISABLED=true) — all endpoints are open");
    } else {
        log::info!("JWT authentication enabled");
    }

    let state = Arc::new(AppState {
        launches: Default::default(),
        config,
        sessions: Mutex::new(HashMap::new()),
        twitch_control: Mutex::new(()),
        runtime,
    });

    // ── API router (management + WebSocket on same port) ──────────────
    let api_app = Router::new()
        .merge(crate::media::routes(&state).await)
        .merge(if gaming {
            Router::new()
                .route("/api/launch", post(handle_launch))
                .route("/api/relay/:session_id", post(handle_relay))
        } else {
            Router::new()
        })
        .route("/api/stop", post(handle_stop))
        .route("/api/sessions", get(handle_sessions))
        .route("/api/runner-inventory", get(handle_runner_inventory))
        .route("/api/runner-settings", put(handle_runner_settings))
        .route("/api/gpu-samples", get(handle_gpu_samples))
        .route("/api/stats/:session_id", get(handle_container_stats))
        .route("/api/twitch/:session_id", post(crate::twitch::control))
        .route("/api/lightrays-ws/:session_id", get(handle_ws_upgrade))
        .route("/api/lightrays-ws/:session_id/preview", get(handle_preview))
        .route("/health", get(handle_health))
        .route("/ready", get(handle_ready))
        .layer(cors.clone())
        .with_state(state.clone());

    // ── Streaming router (WebSocket) ────────────────────────────────────
    let streaming_cors = build_cors_layer(&state.config.cors_origins);
    let streaming_app = Router::new()
        .route("/api/lightrays-ws/:session_id", get(handle_ws_upgrade))
        .route("/api/lightrays-ws/:session_id/preview", get(handle_preview))
        .layer(streaming_cors)
        .with_state(state.clone());

    // ── Metrics router (Prometheus) ─────────────────────────────────────
    let metrics_app = Router::new().route("/metrics", get(handle_metrics));

    log::info!(
        "API server      on http://{}:{}",
        state.config.api_bind_addr,
        api_port
    );
    if gaming {
        log::info!(
            "Streaming server on http://{}:{}",
            state.config.streaming_bind_addr,
            streaming_port
        );
    }
    log::info!(
        "Metrics server   on http://{}:{}",
        state.config.metrics_bind_addr,
        metrics_port
    );

    let api_listener =
        tokio::net::TcpListener::bind(format!("{}:{api_port}", state.config.api_bind_addr)).await?;
    let streaming_listener = if gaming {
        Some(
            tokio::net::TcpListener::bind(format!(
                "{}:{streaming_port}",
                state.config.streaming_bind_addr
            ))
            .await?,
        )
    } else {
        None
    };
    let metrics_listener =
        tokio::net::TcpListener::bind(format!("{}:{metrics_port}", state.config.metrics_bind_addr))
            .await?;

    // Share a single shutdown notify across all servers
    let notify = Arc::new(tokio::sync::Notify::new());
    let n1 = notify.clone();
    let n2 = notify.clone();
    let n3 = notify.clone();

    // Keep sweeping orphans even if idle expiry is disabled at runtime.
    if gaming {
        tokio::spawn(session_timeout_reaper(state.clone()));
    }

    // Drive shutdown notification from the signal
    tokio::spawn({
        let notify = notify.clone();
        async move {
            shutdown_signal(state).await;
            notify.notify_waiters();
        }
    });

    let api_server = axum::serve(api_listener, api_app)
        .with_graceful_shutdown(async move { n1.notified().await });
    let streaming_server = async move {
        if let Some(listener) = streaming_listener {
            axum::serve(listener, streaming_app)
                .with_graceful_shutdown(async move { n2.notified().await })
                .await?;
        }
        Ok::<(), std::io::Error>(())
    };
    let metrics_server = axum::serve(metrics_listener, metrics_app)
        .with_graceful_shutdown(async move { n3.notified().await });

    tokio::try_join!(api_server, streaming_server, metrics_server)?;

    Ok(())
}

/// Build a [`CorsLayer`] from an origins list.
/// A single `*` entry allows any origin; otherwise each entry must be an exact
/// origin string like `https://streamarr.example.com`.
fn build_cors_layer(origins: &[String]) -> CorsLayer {
    use axum::http::{HeaderValue, Method};

    let allow_origin = if origins.iter().any(|o| o == "*") {
        AllowOrigin::any()
    } else {
        let values: Vec<HeaderValue> = origins.iter().filter_map(|o| o.parse().ok()).collect();
        AllowOrigin::list(values)
    };

    CorsLayer::new()
        .allow_origin(allow_origin)
        .allow_methods([Method::GET, Method::POST, Method::OPTIONS])
        .allow_headers(tower_http::cors::Any)
}

async fn shutdown_signal(state: Arc<AppState>) {
    let ctrl_c = async {
        if let Err(e) = tokio::signal::ctrl_c().await {
            log::error!("Failed to install Ctrl+C handler: {}", e);
        }
    };

    #[cfg(unix)]
    let terminate = async {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut sig) => {
                sig.recv().await;
            }
            Err(e) => {
                log::error!("Failed to install SIGTERM handler: {}", e);
                std::future::pending::<()>().await;
            }
        }
    };

    #[cfg(unix)]
    tokio::select! {
        _ = ctrl_c => {},
        _ = terminate => {},
    }

    #[cfg(not(unix))]
    ctrl_c.await;

    log::info!("Shutdown signal received, cleaning up...");
    session_store::stop_all_sessions(&state).await;
    log::info!("Lightrays stopped");
}

// ─────────────────────────────────────────────────────────────────────────────
// Session management
// ─────────────────────────────────────────────────────────────────────────────

/// Prometheus metrics endpoint.
async fn handle_metrics() -> impl IntoResponse {
    match metrics::render_metrics() {
        Ok(body) => (
            StatusCode::OK,
            [(
                axum::http::header::CONTENT_TYPE,
                "text/plain; version=0.0.4; charset=utf-8",
            )],
            body,
        )
            .into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e).into_response(),
    }
}

/// Liveness probe — always returns 200 OK.
async fn handle_health() -> impl IntoResponse {
    Json(serde_json::json!({"status": "ok"}))
}

/// Readiness probe — pings the configured container runtime.
async fn handle_ready(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    match &state.runtime {
        Some(runtime) => match runtime.ping().await {
            Ok(()) => Json(serde_json::json!({"status": "ready", "runtime": true})).into_response(),
            Err(e) => (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(serde_json::json!({"status": "not_ready", "runtime_error": format!("{e}")})),
            )
                .into_response(),
        },
        None => Json(serde_json::json!({"status": "ready", "runtime": false})).into_response(),
    }
}

/// Minimum age a `lightrays-*` container must have before the periodic
/// reaper sweep will treat it as an orphan. Comfortably longer than a
/// launch takes to register the container in the session map, so a
/// just-created container is never mistaken for an orphan mid-launch.
const ORPHAN_SWEEP_MIN_AGE_SECS: i64 = 120;

/// Background task that reaps sessions idle longer than the configured
/// timeout, and — as a standing safety net — reconciles the actually
/// running `lightrays-*` containers against the in-memory session map so a
/// workload the map has lost track of (e.g. after a partial failure) can't
/// leak indefinitely.
async fn session_timeout_reaper(state: Arc<AppState>) {
    loop {
        tokio::time::sleep(Duration::from_secs(60)).await;
        let timeout_secs = state.config.runner.get().session_timeout_secs;
        let timeout = Duration::from_secs(timeout_secs);
        let expired: Vec<String> = if timeout_secs == 0 {
            Vec::new()
        } else {
            let sessions: Vec<(String, Arc<Session>)> = state
                .sessions
                .lock()
                .await
                .iter()
                .map(|(id, session)| (id.clone(), session.clone()))
                .collect();
            let mut expired = Vec::new();
            for (id, session) in sessions {
                // R-H1: never reap a session with a live WebRTC connection —
                // an actively-played session sends input over the data
                // channel (not the signalling WS), so WS-only activity
                // tracking would falsely time it out.
                let mut peers = session.peers.lock().await;
                if peers.len() > 0 {
                    continue;
                }
                let last_activity = *session.last_activity_at.lock().await;
                let input_idle = session.stream.seconds_since_input();
                if last_activity.elapsed() > timeout && input_idle as u64 > timeout_secs {
                    peers.close();
                    expired.push(id);
                }
            }
            expired
        };
        for sid in expired {
            log::info!(
                "Session {} idle-timed out after {}s — stopping",
                sid,
                timeout_secs
            );
            metrics::SESSIONS_IDLE_TIMEOUT_TOTAL.inc();
            session_store::stop_session(&state, &sid).await;
        }

        // Safety-net sweep: kill orphaned containers no live session owns.
        // The active set is rebuilt from the map *after* expiry handling so
        // just-stopped sessions aren't counted as active. `min_age` skips
        // containers younger than a launch window to avoid racing an
        // in-flight launch that hasn't registered its container yet.
        if let Some(runtime) = state.runtime.as_ref() {
            let active: HashSet<String> = state
                .sessions
                .lock()
                .await
                .values()
                .filter_map(|s| s.container_name.clone())
                .collect();
            let removed = runtime
                .reconcile_orphans(&active, ORPHAN_SWEEP_MIN_AGE_SECS)
                .await;
            if removed > 0 {
                log::warn!(
                    "Reaper reconciliation removed {removed} orphaned lightrays container(s)"
                );
            }
        }
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// HTTP handlers
// ─────────────────────────────────────────────────────────────────────────────

#[derive(Deserialize)]
struct Relay {
    urls: String,
    username: String,
    credential: String,
    expires_at: u64,
}

async fn handle_relay(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(relay): Json<Option<Relay>>,
) -> Result<Json<serde_json::Value>, StatusCode> {
    let owner = auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    )
    .map_err(|_| StatusCode::UNAUTHORIZED)?;
    if state.config.jwt_secret.is_empty() || !owner.has_scope(&format!("lightrays:relay:{id}")) {
        return Err(StatusCode::FORBIDDEN);
    }
    let session = state
        .sessions
        .lock()
        .await
        .get(&id)
        .cloned()
        .ok_or(StatusCode::NOT_FOUND)?;
    if session.owner_sub != owner.subject {
        return Err(StatusCode::NOT_FOUND);
    }
    let mut ice = build_ice_servers(&state.config.runner.get());
    if let Some(relay) = relay {
        let endpoint = relay
            .urls
            .strip_prefix("turn:")
            .ok_or(StatusCode::BAD_REQUEST)?;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let ttl = relay.expires_at.saturating_sub(now);
        if !(1..=3660).contains(&ttl)
            || !endpoint.split_once(':').is_some_and(|(host, port)| {
                !host.is_empty()
                    && host
                        .bytes()
                        .all(|c| c.is_ascii_alphanumeric() || b".-".contains(&c))
                    && port.parse::<u16>().is_ok_and(|p| p > 0)
            })
            || relay.username.is_empty()
            || relay.credential.is_empty()
        {
            return Err(StatusCode::BAD_REQUEST);
        }
        let uri = RunnerSettings::relay_uri("turn", endpoint, &relay.username, &relay.credential);
        *session.cloud_relay.lock().await = Some((Instant::now() + Duration::from_secs(ttl), uri));
        // A scoped lease replaces the LAN relay for this connection only.
        ice.retain(|entry| {
            entry["urls"]
                .as_str()
                .is_some_and(|url| url.starts_with("stun:"))
        });
        ice.push(serde_json::json!({"urls":relay.urls,"username":relay.username,"credential":relay.credential}));
    } else {
        // A reconnect starts with the local configuration. Never reuse
        // an earlier Cloud lease after opt-out or disconnect.
        *session.cloud_relay.lock().await = None;
    }
    Ok(Json(serde_json::json!({"ice_servers":ice})))
}

async fn handle_launch(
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
        .or_else(|| std::env::var("LIGHTRAYS_RENDER_NODE").ok())
        .unwrap_or_else(|| "auto".into());
    let card = tokio::task::spawn_blocking(move || {
        let cards = crate::media::gpu::discover(std::path::Path::new("/"));
        crate::media::gpu::game_device(&choice, &cards)
    })
    .await;
    let card = match card {
        Ok(Ok(card)) => card,
        _ => return crate::launch::bad_request("Selected GPU is unavailable").into_response(),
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

    if req.runner_limits.is_some()
        && !principal.has_scope("lightrays:image")
        && !principal.has_scope("lightrays:admin")
    {
        return forbidden("Runner limits require a trusted launch").into_response();
    }

    // S-C1: a `docker_image` runs inside a privileged container, so it is a
    // trusted capability and must additionally pass the registry allowlist.
    // The `lightrays:image` scope marks a caller that has already vetted the
    // image server-side — the streamarr backend mints it for every launch because
    // the image only ever comes from admin-managed container profiles / a
    // superuser-set per-game override, never from the end user. `lightrays:admin`
    // also satisfies it. A caller with neither (e.g. a compromised container
    // holding only a session's `lightrays:ws` ticket) gets a 403.
    if let Some(image) = launch.docker_image.as_deref() {
        if !principal.has_scope("lightrays:admin") && !principal.has_scope("lightrays:image") {
            return forbidden("docker_image requires the lightrays:image or lightrays:admin scope")
                .into_response();
        }
        if let Err(e) =
            crate::launch::validate_image_registry(image, &state.config.allowed_registries)
        {
            return e.into_response();
        }
    }

    // S-C1: app_mounts bind a host directory into the same privileged
    // container, so — exactly like docker_image — they are a trusted,
    // admin-gated capability. A caller holding only a session's `lightrays:ws`
    // ticket (e.g. a compromised session container) must never be able to
    // mount a host path in, so require the same scope. The strict path/prefix
    // validation runs later in `build_container_config`.
    if !launch.app_mounts.is_empty()
        && !principal.has_scope("lightrays:admin")
        && !principal.has_scope("lightrays:image")
    {
        return forbidden("app_mounts requires the lightrays:image or lightrays:admin scope")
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
                    .into_response()
            }
        };
        (to_stop, slot)
    };
    for sid in to_stop {
        log::info!("Stopping existing session {} before relaunch", sid);
        session_store::stop_session(&state, &sid).await;
    }

    // Generate session ID (16 hex chars = 64 bits of entropy)
    let session_id = uuid::Uuid::new_v4().simple().to_string()[..16].to_string();

    let xdg_runtime =
        std::env::var("XDG_RUNTIME_DIR").unwrap_or_else(|_| "/tmp/lightrays-runtime".to_string());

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
    let mut audio_sink = None;
    let mut pulse_module_id = None;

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

    // Create PulseAudio sink if needed
    if launch.start_audio {
        let sink_name = format!("{}{}", pulse::SINK_PREFIX, session_id);
        let timer = metrics::LAUNCH_STAGE_DURATION_SECONDS
            .with_label_values(&["pulse"])
            .start_timer();
        match pulse::create_sink(&sink_name, launch.audio_channels).await {
            Ok(module_id) => {
                timer.observe_duration();
                pulse_module_id = Some(module_id);
                audio_sink = Some(sink_name);
            }
            Err(e) => {
                timer.observe_duration();
                log::warn!("Failed to create PulseAudio sink: {}", e);
            }
        }
    }

    // Start the session workload if the runtime profile requires one.
    if let Some(container_config) = container_config {
        let runtime = match state.runtime.as_ref() {
            Some(r) => r.clone(),
            None => {
                stream.stop();
                if let Some(module_id) = pulse_module_id {
                    pulse::unload_module(module_id).await;
                }
                return (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({"error": "Container runtime not available"})),
                )
                    .into_response();
            }
        };

        // Isolate this session's socket directory before the container mounts
        // it, hard-linking the shared compositor/pulse sockets in. Best-effort:
        // on failure the container still starts (Docker creates the mount
        // source), the game just won't find the Wayland/pulse sockets — logged
        // so it isn't silent.
        if let Err(e) = crate::docker::provision_session_socket_dir(
            &xdg_runtime,
            &session_id,
            wayland_display.as_deref(),
        ) {
            log::warn!("Failed to provision session socket dir for {session_id}: {e}");
        }

        let mut pad_devices = Vec::new();
        if std::env::var("LIGHTRAYS_VIRTUAL_PAD").as_deref() == Ok("1")
            && !container_config
                .env
                .iter()
                .any(|e| e.starts_with("RETRO_ROM="))
        {
            let dir = std::path::Path::new(&xdg_runtime)
                .join("sessions")
                .join(&session_id);
            for _ in 0..launch.controllers {
                let dir = dir.clone();
                match tokio::task::spawn_blocking(move || crate::virtual_pad::Pad::create(&dir))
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
            xdg_runtime_dir: xdg_runtime.clone(),
            audio_sink: audio_sink.clone(),
        };

        let timer = metrics::LAUNCH_STAGE_DURATION_SECONDS
            .with_label_values(&["container"])
            .start_timer();
        match runtime.start(&container_config, &container_session).await {
            Ok(name) => {
                timer.observe_duration();
                metrics::CONTAINERS_STARTED_TOTAL.inc();

                // All virtual pads use the user's deadzone. Only RetroArch
                // also listens for remote gamepad packets over UDP.
                let retro = container_config
                    .env
                    .iter()
                    .any(|e| e.starts_with("RETRO_ROM="));
                let deadzone = container_config
                    .env
                    .iter()
                    .find_map(|e| e.strip_prefix("RETRO_ANALOG_DEADZONE="))
                    .and_then(|v| v.parse::<f64>().ok())
                    .unwrap_or(crate::stream::DEFAULT_GAMEPAD_DEADZONE);
                stream.configure_gamepad(retro.then_some(name.as_str()), deadzone);

                container_name = Some(name);
            }
            Err(e) => {
                timer.observe_duration();
                log::error!("Workload failed for session {}: {e:#}", session_id);
                metrics::LAUNCH_ERRORS_TOTAL
                    .with_label_values(&["container"])
                    .inc();
                stream.stop();
                if let Some(module_id) = pulse_module_id {
                    pulse::unload_module(module_id).await;
                }
                return (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({
                        "error": format!("Workload failed: {e:#}")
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
        uses_sway: runner.gow_compositor == "sway",
        twitch: Mutex::new(None),
        cloud_relay: Mutex::new(None),
        stream,
        title: launch.title.clone(),
        media_id: headers
            .get("x-streamarr-media-id")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| uuid::Uuid::parse_str(v).ok())
            .map(|v| v.to_string()),
        owner_sub: principal.subject.clone(),
        app_id: launch.app_id.clone(),
        container_name: container_name.clone(),
        bitrate_kbps: launch.bitrate_kbps,
        audio_sink,
        pulse_module_id,
        container_dead_rx,
        last_activity_at: Mutex::new(Instant::now()),
        peers: Default::default(),
        preview: Default::default(),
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
                if state_clone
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
                session_store::stop_session(&state_clone, &sid).await;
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
        "App '{}' launched → session {} ({}x{}@{}fps)",
        launch.title,
        session_id,
        launch.width,
        launch.height,
        launch.fps
    );

    Json(serde_json::json!({
        "session_id": session_id,
        "ws_url": format!("/api/lightrays-ws/{session_id}"),
        "ws_ticket": auth::create_ws_ticket(
            &state.config.jwt_secret,
            state.config.runner.get().ws_ticket_ttl_secs,
            &state.config.jwt_audience,
            &principal,
            &session_id,
        ),
        "streaming_port": state.config.streaming_port,
        "ice_servers": build_ice_servers(&state.config.runner.get()),
    }))
    .into_response()
}

fn listed_for(principal: &auth::Principal, owner: &str) -> bool {
    principal.has_scope("lightrays:monitor")
        || (principal.has_scope("lightrays:list") && principal.subject == owner)
}

#[test]
fn monitoring_is_read_only_and_normal_lists_remain_private() {
    let mut viewer = auth::Principal {
        subject: "sam".into(),
        scopes: vec!["lightrays:list".into(), "lightrays:preview".into()],
    };
    assert!(listed_for(&viewer, "sam"));
    assert!(!listed_for(&viewer, "other"));
    viewer.scopes = vec!["lightrays:monitor".into()];
    assert!(listed_for(&viewer, "other"));
    assert!(!viewer.can_access("other"));
}

async fn handle_runner_settings(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(settings): Json<RunnerSettings>,
) -> impl IntoResponse {
    let cfg = &state.config;
    match auth::verify_bearer(&headers, &cfg.jwt_secret, &cfg.jwt_audience) {
        Ok(p) if !cfg.jwt_secret.is_empty() && p.has_scope("lightrays:configure") => (),
        Ok(_) => return forbidden("Missing runner settings scope").into_response(),
        Err(e) => return e.into_response(),
    }
    match tokio::task::spawn_blocking(move || {
        state
            .config
            .runner
            .save(settings, &state.config.allowed_registries)
    })
    .await
    {
        Ok(Ok(response)) => Json(response).into_response(),
        Ok(Err(SaveFailure::Stale)) => StatusCode::CONFLICT.into_response(),
        Ok(Err(SaveFailure::Invalid)) => StatusCode::UNPROCESSABLE_ENTITY.into_response(),
        _ => StatusCode::SERVICE_UNAVAILABLE.into_response(),
    }
}

async fn handle_runner_inventory(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> impl IntoResponse {
    let cfg = &state.config;
    if cfg.jwt_secret.is_empty() {
        return forbidden("Runner inventory requires authentication").into_response();
    }
    match auth::verify_bearer(&headers, &cfg.jwt_secret, &cfg.jwt_audience) {
        Ok(p) if p.has_scope("lightrays:inventory") => (),
        Ok(_) => return forbidden("Missing inventory scope").into_response(),
        Err(e) => return e.into_response(),
    }
    let runner = cfg.runner.get();
    let apps = if cfg.runtime_backend == RuntimeBackend::Docker {
        match tokio::task::spawn_blocking(crate::local_apps::inventory).await {
            Ok(Ok(rows)) => rows,
            _ => return StatusCode::SERVICE_UNAVAILABLE.into_response(),
        }
    } else {
        vec![]
    };
    let (memory, cpu, _) = crate::docker::resource_limits();
    let vulkan = if state.runtime.is_some() {
        tokio::task::spawn_blocking(crate::pipeline::vulkan::inventory)
            .await
            .unwrap_or_default()
    } else {
        Vec::new()
    };
    Json(serde_json::json!({
        "vulkan_encoders": vulkan,
        "runtime": format!("{:?}", cfg.runtime_backend),
        "runtime_available": state.runtime.is_some(),
        "compositor": runner.gow_compositor,
        "settings": runner.public(),
        "memory_mb": memory.map(|n| n / 1048576),
        "cpu_millis": cpu.map(|n| n / 1000000),
        "max_sessions": runner.max_sessions_global,
        "per_user": runner.max_sessions_per_user,
        "grace_seconds": runner.reconnect_grace_secs,
        "apps": apps
    }))
    .into_response()
}

async fn handle_sessions(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> impl IntoResponse {
    let owner = match auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    ) {
        Ok(p) if p.has_scope("lightrays:list") || p.has_scope("lightrays:monitor") => p,
        Ok(_) => return forbidden("Missing session list scope").into_response(),
        Err(e) => return e.into_response(),
    };
    let monitor = owner.has_scope("lightrays:monitor");
    let visible: Vec<_> = state
        .sessions
        .lock()
        .await
        .iter()
        .filter(|(_, s)| listed_for(&owner, &s.owner_sub))
        .map(|(id, s)| (id.clone(), s.clone()))
        .collect();
    let mut sessions = Vec::new();
    for (id, s) in visible {
        let devices = s.peers.lock().await.len();
        let mut row = serde_json::json!({
            "session_id": id, "media_id": s.media_id, "title": s.title, "devices": devices,
            "input_idle_seconds": s.stream.seconds_since_input(),
        });
        if monitor {
            row["user_id"] = s.owner_sub.clone().into();
            row["target_kbps"] = s.bitrate_kbps.into();
            row["capture"] = s.stream.frames.capture_name().into();
        } else if owner.has_scope("lightrays:preview") {
            if let Some(image) = preview_frame(&s, false).await {
                row["preview"] = serde_json::Value::String(glib::base64_encode(&image).to_string());
            }
        }
        sessions.push(row);
    }
    if monitor {
        return Json(serde_json::json!({"sessions":sessions})).into_response();
    }
    Json(serde_json::json!({"sessions":sessions,"ice_servers":build_ice_servers(&state.config.runner.get())}))
        .into_response()
}

#[derive(Deserialize)]
struct StopRequest {
    session_id: String,
}

async fn handle_stop(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(req): Json<StopRequest>,
) -> impl IntoResponse {
    let principal = match auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    ) {
        Ok(principal) => principal,
        Err(e) => return e.into_response(),
    };

    let session = { state.sessions.lock().await.get(&req.session_id).cloned() };
    let Some(session) = session else {
        return (
            StatusCode::NOT_FOUND,
            Json(serde_json::json!({"error": "Session not found"})),
        )
            .into_response();
    };
    if !principal.can_access(&session.owner_sub) {
        return forbidden("Not authorized for this session").into_response();
    }

    {
        let mut peers = session.peers.lock().await;
        // A previous client may still POST /stop when its socket closes.
        if peers.shared && !principal.has_scope("lightrays:end") {
            return Json(serde_json::json!({"status":"detached"})).into_response();
        }
        peers.close();
    }
    session_store::stop_session(&state, &req.session_id).await;
    Json(serde_json::json!({"status": "stopped"})).into_response()
}

mod gpu;
mod resources;
use gpu::{gpu_samples, server_gpu_percent};

#[derive(Deserialize)]
struct SampleQuery {
    #[serde(default)]
    system: bool,
}

async fn handle_gpu_samples(
    State(state): State<Arc<AppState>>,
    Query(query): Query<SampleQuery>,
    headers: HeaderMap,
) -> impl IntoResponse {
    let cfg = &state.config;
    if cfg.jwt_secret.is_empty() {
        return forbidden("Signed request required").into_response();
    }
    match auth::verify_bearer(&headers, &cfg.jwt_secret, &cfg.jwt_audience) {
        Ok(p) if p.has_scope("lightrays:metrics") => {
            // Older Streamarr servers consume an array. Keep the same scope,
            // endpoint and GPU cache for the optional, richer snapshot.
            if !query.system {
                return Json(gpu_samples().await).into_response();
            }
            let (gpus, counters) = tokio::join!(gpu_samples(), resources::read());
            Json(serde_json::json!({
                "hostname": cfg.runner.get().hostname(),
                "counters": counters,
                "gpus": gpus,
            }))
            .into_response()
        }
        Ok(_) => forbidden("Missing metrics scope").into_response(),
        Err(e) => e.into_response(),
    }
}

/// Return Docker container CPU + memory stats and optional GPU utilization.
async fn handle_container_stats(
    Path(session_id): Path<String>,
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> impl IntoResponse {
    let principal = match auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    ) {
        Ok(principal) => principal,
        Err(e) => return e.into_response(),
    };

    let session = state.sessions.lock().await.get(&session_id).cloned();
    let session = match session {
        Some(s) => s,
        None => {
            return (
                axum::http::StatusCode::NOT_FOUND,
                Json(serde_json::json!({"error": "Session not found"})),
            )
                .into_response()
        }
    };
    if !principal.can_access(&session.owner_sub) {
        return forbidden("Not authorized for this session").into_response();
    }

    let container_name = match &session.container_name {
        Some(name) => name.clone(),
        None => {
            return Json(serde_json::json!({
                "cpu_percent": 0.0,
                "mem_used": 0,
                "mem_limit": 0
            }))
            .into_response()
        }
    };

    let runtime = match state.runtime.as_ref() {
        Some(r) => r.clone(),
        None => {
            return (
                axum::http::StatusCode::SERVICE_UNAVAILABLE,
                Json(serde_json::json!({"error": "Container runtime not available"})),
            )
                .into_response()
        }
    };

    match runtime.stats(&container_name).await {
        Ok(stats) => {
            let mut data = serde_json::json!(stats);
            if let Some(percent) = server_gpu_percent(&session.stream.render_node()).await {
                data["gpu_percent"] = percent.into();
            }
            Json(data).into_response()
        }
        Err(e) => {
            log::warn!("Failed to get stats for {}: {}", container_name, e);
            (
                axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                Json(serde_json::json!({ "error": format!("{e}") })),
            )
                .into_response()
        }
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// WebSocket signaling
// ─────────────────────────────────────────────────────────────────────────────

const PREVIEW_INTERVAL: Duration = Duration::from_millis(167);

// Share the latest JPEG between concurrent cards and notification snapshots.
// Never touch the player, input, or inactivity lifecycle from a preview.
async fn preview_frame(session: &Session, live: bool) -> Option<Vec<u8>> {
    let ttl = if live {
        Duration::from_millis(150)
    } else {
        Duration::from_secs(8)
    };
    let width = if live { 384 } else { 640 };
    let mut cached = session.preview.lock().await;
    if let Some((at, cached_width, frame)) = cached.as_ref() {
        if *cached_width <= width && at.elapsed() < ttl {
            return frame.clone();
        }
    }
    let stream = session.stream.clone();
    let at = Instant::now();
    let image = tokio::task::spawn_blocking(move || stream.preview(width))
        .await
        .ok()
        .flatten();
    *cached = Some((at, width, image.clone()));
    image
}

async fn handle_preview(
    ws: WebSocketUpgrade,
    Path(id): Path<String>,
    headers: HeaderMap,
    State(state): State<Arc<AppState>>,
) -> impl IntoResponse {
    let cfg = &state.config;
    let principal = match auth::verify_ws_token(
        &headers,
        &cfg.jwt_secret,
        &cfg.jwt_audience,
        &format!("preview:{id}"),
    ) {
        Ok(p) if p.has_scope("lightrays:ws") => p,
        Ok(_) => return forbidden("Preview ticket required").into_response(),
        Err(e) => return e.into_response(),
    };
    let session = state.sessions.lock().await.get(&id).cloned();
    let Some(session) = session.filter(|s| s.owner_sub == principal.subject) else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let weak = Arc::downgrade(&session);
    ws.protocols(["lightrays"])
        .max_message_size(128)
        .max_frame_size(128)
        .on_upgrade(move |mut socket| async move {
            let mut tick = tokio::time::interval(PREVIEW_INTERVAL);
            tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            let deadline = tokio::time::sleep(Duration::from_secs(60));
            tokio::pin!(deadline);
            let mut last = None;
            loop {
                tokio::select! {
                    _ = &mut deadline => break,
                    msg = socket.recv() => {
                        if !matches!(msg, Some(Ok(Message::Ping(_) | Message::Pong(_)))) {
                            break;
                        }
                    }
                    _ = tick.tick() => {
                        let Some(session) = weak.upgrade() else { break };
                        let Some(frame) = preview_frame(&session, true).await else { continue };
                        if last.as_ref() == Some(&frame) {
                            continue;
                        }
                        last = Some(frame.clone());
                        let send = socket.send(Message::Binary(frame));
                        if !matches!(tokio::time::timeout(Duration::from_secs(2), send).await, Ok(Ok(()))) {
                            break;
                        }
                    }
                }
            }
        })
        .into_response()
}

async fn handle_ws_upgrade(
    ws: WebSocketUpgrade,
    Path(session_id): Path<String>,
    Query(query): Query<WsAuthQuery>,
    headers: HeaderMap,
    State(state): State<Arc<AppState>>,
) -> impl IntoResponse {
    let principal = match auth::verify_ws_token(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
        &session_id,
    ) {
        Ok(principal) => principal,
        Err(e) => return e.into_response(),
    };

    let session = { state.sessions.lock().await.get(&session_id).cloned() };
    let Some(session) = session else {
        return (
            StatusCode::NOT_FOUND,
            Json(serde_json::json!({"error": "Session not found"})),
        )
            .into_response();
    };
    if !principal.can_access(&session.owner_sub) {
        return forbidden("Not authorized for this session").into_response();
    }

    let preference = match query.codecs.as_deref() {
        Some(codecs) => crate::encoder::VideoPreference::from_client(codecs, |codec| {
            session.stream.frames.available(codec)
        }),
        None => crate::encoder::VideoPreference::from_header(
            headers.get("x-streamarr-hevc").map(|v| v.as_bytes()),
        ),
    };
    let takeover = principal.has_scope("lightrays:takeover");
    let shared = takeover || principal.has_scope("lightrays:join");
    if shared && principal.subject != session.owner_sub {
        return forbidden("Only the owner can join").into_response();
    }
    ws.protocols(["lightrays"])
        .on_upgrade(move |socket| {
            handle_websocket(
                socket, session_id, state, preference, shared, takeover, query,
            )
        })
        .into_response()
}

async fn handle_websocket(
    socket: WebSocket,
    session_id: String,
    state: Arc<AppState>,
    preference: crate::encoder::VideoPreference,
    shared: bool,
    mut takeover: bool,
    query: WsAuthQuery,
) {
    let bounds = query.fit_width.zip(query.fit_height);
    let instance = query
        .instance
        .and_then(|id| uuid::Uuid::parse_str(&id).ok());
    let (mut ws_tx, mut ws_rx) = socket.split();

    // Look up session
    let session = { state.sessions.lock().await.get(&session_id).cloned() };

    let session = match session {
        Some(s) => s,
        None => {
            let _ = ws_tx
                .send(Message::Text(
                    serde_json::json!({"error": "Session not found"}).to_string(),
                ))
                .await;
            return;
        }
    };

    let Ok(mut peer) = session.stream.peer(bounds.filter(|_| shared)) else {
        return;
    };
    let mut peers = session.peers.lock().await;
    let handoff = query.handoff == Some(true) && instance.is_some();
    let admission = peers.enter_instance(shared, instance, handoff);
    if let Some((id, _)) = &admission {
        peer.register_inputs(*id, takeover, &session_id);
    }
    drop(peers);
    let Some((id, mut disconnected)) = admission else {
        let _ = ws_tx
            .send(Message::Text(
                serde_json::json!({"error":"session already has an active stream"}).to_string(),
            ))
            .await;
        return;
    };
    let mut compositor_error = session.compositor_error.clone();
    log::info!("WebSocket connected for session {}", session_id);
    if session
        .had_first_connect
        .swap(true, std::sync::atomic::Ordering::Relaxed)
    {
        metrics::WS_RECONNECTS_TOTAL.inc();
    }

    *session.last_activity_at.lock().await = Instant::now();

    // Clone the container death watcher
    let mut container_dead_rx = session.container_dead_rx.clone();

    // Pipeline error watcher — the GStreamer bus-watch threads fire this
    // on a fatal ERROR/EOS (or a failed resize rebuild) so we tear the
    // session down instead of streaming a frozen frame (R-M3/R-M4/R-M6).
    let (pipeline_error_tx, mut pipeline_error_rx) = tokio::sync::watch::channel(false);
    peer.set_error_sender(pipeline_error_tx);

    // Create signaling channel
    let (sig_tx, mut sig_rx) = tokio::sync::mpsc::unbounded_channel();

    // Start WebRTC pipeline (blocking GStreamer operation)
    let stream = peer.clone();
    let audio_device = session
        .audio_sink
        .as_ref()
        .map(|s| format!("{s}.monitor"))
        .unwrap_or_default();
    let pulse_server = std::env::var("LIGHTRAYS_PULSE_SERVER").unwrap_or_default();
    let bitrate = query
        .start_kbps
        .filter(|v| (1000..=150000).contains(v))
        .unwrap_or(session.bitrate_kbps);
    let gcc = query.gcc.unwrap_or(false);
    let motion = query.motion.unwrap_or(false);
    let busy = server_gpu_percent(&session.stream.render_node())
        .await
        .is_some_and(|p| p >= 90);
    let runner = state.config.runner.get();
    let stun_server = runner.stun_server.clone();
    let turn_server = session
        .cloud_relay
        .lock()
        .await
        .take()
        .filter(|(until, _)| *until > Instant::now())
        .map(|(_, uri)| uri)
        .unwrap_or_else(|| runner.turn_gstreamer_url());

    let webrtc_result = tokio::task::spawn_blocking(move || {
        stream.set_video_preference(
            preference,
            gcc,
            busy,
            motion,
            query.prefer_lan == Some(true),
        );
        stream.start_webrtc(
            bitrate,
            &audio_device,
            &pulse_server,
            &stun_server,
            &turn_server,
            sig_tx,
        )
    })
    .await;

    // A client negotiating optional codecs can reconnect with H.264.
    let encoder_failure =
        if query.codecs.is_some() && preference != crate::encoder::VideoPreference::H264 {
            PeerExit::Disconnected
        } else {
            PeerExit::Failed
        };
    if !matches!(webrtc_result, Ok(Ok(()))) {
        metrics::WEBRTC_FAILURES_TOTAL.inc();
        log::error!("WebRTC start failed: {webrtc_result:?}");
        let _ = ws_tx
            .send(Message::Text(
                serde_json::json!({"error":"WebRTC start failed"}).to_string(),
            ))
            .await;
        finish_peer(state, session, session_id, id, peer, encoder_failure, None).await;
        return;
    }
    metrics::WEBRTC_CONNECTIONS_TOTAL.inc();
    metrics::WEBRTC_CONNECTIONS_ACTIVE.inc();

    // Periodic ping keeps the signalling WebSocket alive through proxies
    // (Cloudflare drops idle WebSockets after ~100 s). Once WebRTC has
    // connected and input flows over the data channel, the signalling WS
    // goes silent and would otherwise be reaped, killing resize and the
    // session along with it.
    let mut ping_interval = tokio::time::interval(std::time::Duration::from_secs(25));
    ping_interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    // Skip the immediate first tick — we don't need to ping at t=0.
    ping_interval.tick().await;

    // Set when the message loop breaks because of a fatal pipeline error,
    // so the post-loop cleanup skips the reconnect grace window.
    let mut exit = PeerExit::Disconnected;
    let mut limits = None;

    let mut feedback = tokio::time::interval(std::time::Duration::from_millis(8));
    feedback.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut timing = tokio::time::interval(Duration::from_secs(1));
    timing.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    timing.reset();
    let ready_timeout = tokio::time::sleep(Duration::from_secs(30));
    tokio::pin!(ready_timeout);
    let mut waiting = shared || handoff;
    let (aura_tx, mut aura_rx) = tokio::sync::mpsc::channel(1);
    let mut last_aura = None::<Instant>;
    let mut aura_busy = false;
    let mut aura_pts = None;
    // Message loop: multiplex between browser→server, GStreamer→browser, and container death
    loop {
        tokio::select! {
            _ = disconnected.changed() => {
                let _ = ws_tx.send(Message::Text(r#"{"type":"detached"}"#.into())).await;
                // Older desktop players treat a missing Close frame as a network loss.
                let _ = ws_tx.send(Message::Close(None)).await;
                break;
            }
            _ = compositor_error.changed() => {exit=PeerExit::Failed;break;}
            _ = &mut ready_timeout, if waiting => {break;}
            msg = ws_rx.next() => {
                match msg {
                    Some(Ok(Message::Text(text))) => {
                        if text.starts_with(r#"{"type":"aura","#) {
                            if !waiting && !aura_busy && text.len() <= 1024
                                && !last_aura.is_some_and(|t| t.elapsed() < Duration::from_millis(190))
                            {
                                if let Ok(req) = serde_json::from_str::<crate::aura::Request>(&text) {
                                    if req.icon.len() == 144 {
                                        last_aura = Some(Instant::now());
                                        aura_busy = true;
                                        let tx = aura_tx.clone();
                                        let stream = session.stream.clone();
                                        tokio::task::spawn_blocking(move || {
                                            // A Vulkan preview can wait for the next frame. Keep the
                                            // signalling loop responsive and discard repeated PTS.
                                            let result = stream.latest_frame().and_then(|frame| {
                                                let pts = frame.buffer()?.pts()?;
                                                if Some(pts) == aura_pts { return None; }
                                                let present = crate::aura::inspect(&frame, &req.icon);
                                                Some((pts,serde_json::json!({"type":"aura","id":req.id,"present":present}).to_string()))
                                            });
                                            let _ = tx.try_send(result);
                                        });
                                    }
                                }
                            }
                            continue;
                        }
                        *session.last_activity_at.lock().await = Instant::now();
                        if text.starts_with(r#"{"type":"idle_limits","#) {
                            if let Ok(value) = serde_json::from_str::<IdleLimits>(&text) {
                                limits = Some(value);
                            }
                            continue;
                        }
                        // This socket is already authenticated for this exact game.
                        // A deliberate detach releases only this peer. The idle reaper
                        // owns the game's lifetime until a client resumes it.
                        if text == r#"{"type":"keep_active"}"# {
                            peer.release_inputs();
                            exit = PeerExit::KeepActive;
                            let _ = ws_tx.send(Message::Text(r#"{"type":"detached"}"#.into())).await;
                            let _ = ws_tx.send(Message::Close(None)).await;
                            break;
                        }
                        if text == r#"{"type":"ready"}"# || (waiting && serde_json::from_str::<serde_json::Value>(&text)
                            .is_ok_and(|msg| msg["type"] == "ready")) {
                            waiting=false;
                            if handoff {
                                session.peers.lock().await.ready(id);
                            }
                            if takeover {
                                let peers=session.peers.lock().await;
                                peer.take_inputs();
                                peers.takeover(id);
                                takeover=false;
                            }
                        } else {
                            handle_ws_message(&text, &session, &state, &peer);
                        }
                    }
                    Some(Ok(Message::Ping(_) | Message::Pong(_))) => {
                        // axum auto-replies to Ping with Pong; nothing to do for Pong replies to our pings.
                    }
                    Some(Ok(Message::Close(_))) | None => break,
                    Some(Err(e)) => {
                        log::warn!("WebSocket error: {}", e);
                        break;
                    }
                    _ => {}
                }
            }
            _ = timing.tick() => {
                if ws_tx.send(Message::Text(peer.timing_report())).await.is_err() { break; }
            }
            _ = feedback.tick() => {
                for msg in session.stream.feedback() {
                    if ws_tx.send(Message::Text(msg)).await.is_err() { break; }
                }
            }
            Some(result) = aura_rx.recv() => {
                aura_busy = false;
                if let Some((pts, message)) = result {
                    aura_pts = Some(pts);
                    if ws_tx.send(Message::Text(message)).await.is_err() { break; }
                }
            }
            sig = sig_rx.recv() => {
                match sig {
                    Some(SignalingMessage::Bandwidth(kbps)) => {
                        let json = serde_json::json!({"type":"bandwidth","kbps":kbps}).to_string();
                        if ws_tx.send(Message::Text(json)).await.is_err() { break; }
                    }
                    Some(SignalingMessage::SdpOffer(sdp)) => {
                        let json = serde_json::json!({"type": "offer", "sdp": sdp}).to_string();
                        if ws_tx.send(Message::Text(json)).await.is_err() {
                            break;
                        }
                    }
                    Some(SignalingMessage::IceCandidate { mline_index, candidate }) => {
                        let json = serde_json::json!({
                            "type": "ice",
                            "candidate": candidate,
                            "sdpMLineIndex": mline_index,
                        }).to_string();
                        if ws_tx.send(Message::Text(json)).await.is_err() {
                            break;
                        }
                    }
                    None => break,
                }
            }
            _ = container_dead_rx.changed() => {
                let exit_code = *container_dead_rx.borrow_and_update();
                if let Some(code) = exit_code {
                    log::info!("Container died for session {} (exit code {}) — notifying client", session_id, code);
                    let json = serde_json::json!({
                        "type": "container_died",
                        "exit_code": code,
                    }).to_string();
                    let _ = ws_tx.send(Message::Text(json)).await;
                    break;
                }
            }
            _ = pipeline_error_rx.changed() => {
                if *pipeline_error_rx.borrow_and_update() {
                    log::warn!("Pipeline error for session {} — tearing down", session_id);
                    let json = serde_json::json!({ "type": "pipeline_error" }).to_string();
                    let _ = ws_tx.send(Message::Text(json)).await;
                    exit = encoder_failure;
                    break;
                }
            }
            _ = ping_interval.tick() => {
                if ws_tx.send(Message::Ping(Vec::new())).await.is_err() {
                    break;
                }
            }
        }
    }

    metrics::WEBRTC_CONNECTIONS_ACTIVE.dec();
    log::info!("WebSocket closed for session {}", session_id);
    finish_peer(state, session, session_id, id, peer, exit, limits).await;
}

#[derive(Deserialize)]
struct IdleLimits {
    game_minutes: u16,
    twitch_minutes: u16,
}

impl IdleLimits {
    fn delays(&self, game: Option<u64>, twitch: u64) -> (Option<u64>, u64) {
        let desired = u64::from(self.game_minutes.clamp(1, 60)) * 60;
        let lifetime = desired.min(game.unwrap_or(desired));
        (
            Some(lifetime),
            twitch
                .min(u64::from(self.twitch_minutes) * 60)
                .min(lifetime),
        )
    }
}

#[test]
fn disconnected_limits_never_extend_the_host_or_game_deadline() {
    let limits = IdleLimits {
        game_minutes: 20,
        twitch_minutes: 10,
    };
    assert_eq!(limits.delays(Some(3600), 3600), (Some(1200), 600));
    assert_eq!(limits.delays(Some(300), 3600), (Some(300), 300));
    assert_eq!(limits.delays(None, 30), (Some(1200), 30));
    assert_eq!(limits.delays(Some(0), 3600), (Some(0), 0));
    let now = IdleLimits {
        game_minutes: 60,
        twitch_minutes: 0,
    };
    assert_eq!(now.delays(None, 3600), (Some(3600), 0));
}

enum PeerExit {
    Disconnected,
    Failed,
    KeepActive,
}

impl PeerExit {
    fn cleanup_delay(self, grace: u64) -> Option<u64> {
        match self {
            Self::Disconnected => Some(grace),
            Self::Failed => Some(0),
            Self::KeepActive => None,
        }
    }
}

#[test]
fn explicit_keep_skips_short_disconnect_cleanup_only() {
    assert_eq!(PeerExit::Disconnected.cleanup_delay(30), Some(30));
    assert_eq!(PeerExit::Failed.cleanup_delay(30), Some(0));
    assert_eq!(PeerExit::KeepActive.cleanup_delay(30), None);
}

async fn finish_peer(
    state: Arc<AppState>,
    session: Arc<Session>,
    session_id: String,
    id: u64,
    peer: StreamSession,
    exit: PeerExit,
    limits: Option<IdleLimits>,
) {
    peer.release_inputs();
    let _ = tokio::task::spawn_blocking(move || peer.stop_webrtc_pipeline()).await;
    let mut peers = session.peers.lock().await;
    let Some(generation) = peers.leave(id) else {
        return;
    };
    // Count idle time from the last departure, even after a long input-free session.
    *session.last_activity_at.lock().await = Instant::now();
    session.stream.release_gamepad();
    drop(peers);
    let runner = state.config.runner.get();
    let game = exit.cleanup_delay(runner.reconnect_grace_secs);
    let twitch = runner.twitch_grace_secs;
    let (delay, twitch_delay) = limits.map_or((game, twitch), |l| l.delays(game, twitch));
    // Stop only this broadcast if the last device stays away. Rejoining
    // invalidates both timers, even if it immediately disconnects again.
    if delay.is_none_or(|d| twitch_delay < d) {
        let weak = Arc::downgrade(&session);
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_secs(twitch_delay)).await;
            if let Some(session) = weak.upgrade() {
                let mut slot = session.twitch.lock().await;
                if session.peers.lock().await.unattended(generation) && slot.take().is_some() {
                    log::info!("Twitch stopped after {twitch_delay}s without a player");
                }
            }
        });
    }
    let Some(delay) = delay else { return };
    tokio::spawn(async move {
        tokio::time::sleep(Duration::from_secs(delay)).await;
        if session.peers.lock().await.expire(generation) {
            session_store::stop_session(&state, &session_id).await;
        }
    });
}

fn handle_ws_message(text: &str, session: &Session, state: &Arc<AppState>, peer: &StreamSession) {
    let data: serde_json::Value = match serde_json::from_str(text) {
        Ok(v) => v,
        Err(_) => {
            log::warn!("Invalid JSON in WebSocket: {}", text);
            return;
        }
    };

    let msg_type = data.get("type").and_then(|v| v.as_str()).unwrap_or("");

    match msg_type {
        "answer" => {
            let sdp = data.get("sdp").and_then(|v| v.as_str()).unwrap_or("");
            if let Err(e) = peer.set_remote_answer(sdp) {
                log::error!("Failed to set remote answer: {}", e);
            }
        }
        "ice" => {
            let mline_index = data
                .get("sdpMLineIndex")
                .and_then(|v| v.as_u64())
                .unwrap_or(0) as u32;
            let candidate = data.get("candidate").and_then(|v| v.as_str()).unwrap_or("");
            if let Err(e) = peer.add_ice_candidate(mline_index, candidate) {
                log::error!("Failed to add ICE candidate: {}", e);
            }
        }
        "quality" => {
            if let (Some(kbps @ 1000..=150000), Some(fps @ 15..=240)) =
                (data["bitrate"].as_u64(), data["fps"].as_u64())
            {
                peer.tune_peer(kbps as u32, fps as u32);
                if let Some(scale @ (50 | 67 | 80 | 100)) = data["scale"].as_u64() {
                    peer.scale_encoder(scale as u32);
                }
            }
        }
        "keyframe" => {
            peer.request_keyframe();
        }
        "resize" => {
            let width = data.get("width").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
            let height = data.get("height").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
            if width > 0 && height > 0 {
                // In sway mode, live-resize the in-container compositor's
                // output so the Steam UI re-lays-out at the new size —
                // gamescope pins -W/-H at launch and can't. Fire-and-forget:
                // if it fails the UI just keeps its previous layout while the
                // stream rebuild below still applies.
                if session.uses_sway {
                    if let (Some(runtime), Some(container)) =
                        (state.runtime.clone(), session.container_name.clone())
                    {
                        tokio::spawn(async move {
                            let res = format!("{width}x{height}");
                            // sway listens at $XDG_RUNTIME_DIR/sway-ipc.<uid>.<pid>.sock
                            // (it ignores a pre-set SWAYSOCK), and /tmp/sockets is a
                            // shared mount so stale sockets from past sessions linger —
                            // probe each candidate and use the one that answers.
                            // With a per-session runtime dir sway binds the
                            // deterministic $SWAYSOCK (/tmp/sockets/sway.socket);
                            // fall back to the pid-named default if it ever
                            // couldn't. Probe each and use the one that answers.
                            let script = format!(
                                "for s in /tmp/sockets/sway.socket /tmp/sockets/sway-ipc.*.sock; do \
                                   SWAYSOCK=\"$s\" swaymsg -t get_version >/dev/null 2>&1 && \
                                   exec env SWAYSOCK=\"$s\" swaymsg output '*' resolution {res}; \
                                 done; exit 1"
                            );
                            if let Err(e) = runtime
                                .exec(
                                    &container,
                                    vec!["sh".into(), "-c".into(), script],
                                    Vec::new(),
                                )
                                .await
                            {
                                log::warn!("sway output resize failed: {e}");
                            }
                        });
                    }
                }
                // Run on a blocking worker so the signalling loop stays
                // responsive (pings, ICE forwarding, container-died, the
                // next WS message) while GStreamer rebuilds the pipeline.
                // change_resolution coalesces concurrent calls via
                // pending_target — multiple rapid resize messages collapse
                // to at most one extra rebuild.
                let stream = peer.clone();
                tokio::task::spawn_blocking(move || {
                    if let Err(e) = stream.change_resolution(width, height) {
                        log::warn!("Resolution change failed: {}", e);
                    }
                });
            }
        }
        // Keep fallback input on the same rate budget and idle tracking as WebRTC.
        kind if matches!(
            kind,
            "key" | "mousemove" | "mouseabs" | "mousebutton" | "wheel"
        ) || crate::input::is_gamepad_message(kind) =>
        {
            peer.send_input(text);
        }
        _ => {
            log::warn!("Unknown WS message type: {}", msg_type);
        }
    }
}
