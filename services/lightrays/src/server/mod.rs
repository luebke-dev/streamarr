//! HTTP listeners, route registration and service lifecycle.

mod admin;
pub(crate) mod auth;
mod gpu;
mod launch;
pub(crate) mod metrics;
mod preview;
mod resources;
mod sessions;
mod signaling;
pub(crate) mod state;

use crate::config::ServerConfig;
use crate::runtime::Connection;
use crate::server::state::AppState;
use crate::stream::pulse;

use anyhow::Result;
use axum::{
    extract::State,
    http::StatusCode,
    response::IntoResponse,
    routing::{get, post, put},
    Json, Router,
};
use std::collections::{HashMap, HashSet};
use std::sync::Arc;
use tokio::sync::Mutex;
use tower_http::cors::{AllowOrigin, CorsLayer};

pub async fn run_server(config: ServerConfig) -> Result<()> {
    let api_port = config.api_port;
    let streaming_port = config.streaming_port;
    let metrics_port = config.metrics_port;

    let gaming = crate::games_enabled();
    let media = crate::media::enabled();
    anyhow::ensure!(
        !media || !config.jwt_secret.is_empty(),
        "A media runner requires a signing key"
    );
    let connection = if media || gaming {
        match Connection::open(config.runtime_backend).await {
            Ok(client) => Some(client),
            Err(error) if !media => {
                log::warn!("Game container runtime unavailable: {error}");
                None
            }
            Err(error) => {
                return Err(error.context("Media requires a Docker or Kubernetes runtime"))
            }
        }
    } else {
        None
    };
    let runtime = connection
        .as_ref()
        .filter(|_| gaming)
        .map(|c| c.games(&config));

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
        media_encoders: Default::default(),
        launches: Default::default(),
        config,
        sessions: Mutex::new(HashMap::new()),
        twitch_control: Mutex::new(()),
        runtime,
    });

    use crate::stream::gesture;

    // ── API router (management + WebSocket on same port) ──────────────
    let api_app = Router::new()
        .merge(crate::media::routes(&state, connection.filter(|_| media)).await?)
        .merge(if gaming {
            Router::new()
                .route("/api/launch", post(launch::handle_launch))
                .route(
                    "/api/input/:session_id",
                    post(gesture::control::<gesture::Command>),
                )
                .route(
                    "/api/keyboard-mouse/:session_id",
                    post(gesture::control::<gesture::KeyboardMouse>),
                )
                .route("/api/snapshot/:session_id", get(preview::handle_snapshot))
                .route("/api/relay/:session_id", post(sessions::handle_relay))
        } else {
            Router::new()
        })
        .route("/api/stop", post(sessions::handle_stop))
        .route("/api/sessions", get(sessions::handle_sessions))
        .route("/api/runner-inventory", get(admin::handle_runner_inventory))
        .route("/api/runner-settings", put(admin::handle_runner_settings))
        .route("/api/gpu-samples", get(admin::handle_gpu_samples))
        .route("/api/stats/:session_id", get(admin::handle_container_stats))
        .route(
            "/api/twitch/:session_id",
            post(crate::stream::broadcast::control),
        )
        .route(
            "/api/lightrays-ws/:session_id",
            get(signaling::handle_ws_upgrade),
        )
        .route(
            "/api/lightrays-ws/:session_id/preview",
            get(preview::handle_preview),
        )
        .route("/health", get(handle_health))
        .route("/ready", get(handle_ready))
        .layer(cors.clone())
        .with_state(state.clone());

    // ── Streaming router (WebSocket) ────────────────────────────────────
    let streaming_cors = build_cors_layer(&state.config.cors_origins);
    let streaming_app = Router::new()
        .route(
            "/api/lightrays-ws/:session_id",
            get(signaling::handle_ws_upgrade),
        )
        .route(
            "/api/lightrays-ws/:session_id/preview",
            get(preview::handle_preview),
        )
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
        tokio::spawn(sessions::session_timeout_reaper(state.clone()));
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
    state::stop_all_sessions(&state).await;
    log::info!("Lightrays stopped");
}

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
    let media = state.media_encoders.get().is_some();
    if crate::media::enabled() && !media {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(serde_json::json!({"status":"not_ready", "media":"waiting_for_worker"})),
        )
            .into_response();
    }
    match &state.runtime {
        Some(runtime) => match runtime.ping().await {
            Ok(()) => Json(serde_json::json!({"status": "ready", "runtime": true})).into_response(),
            Err(e) => (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(serde_json::json!({"status": "not_ready", "runtime_error": format!("{e}")})),
            )
                .into_response(),
        },
        None => Json(serde_json::json!({"status": "ready", "runtime": media})).into_response(),
    }
}
