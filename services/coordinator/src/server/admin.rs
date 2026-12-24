//! Live settings, host inventory and resource samples.

use super::auth;
use super::gpu::gpu_samples;
use super::gpu::server_gpu_percent;
use super::resources;
use crate::config::runner::{RunnerSettings, SaveFailure};
use crate::config::RuntimeBackend;
use crate::runtime::launch::forbidden;
use crate::server::state::AppState;

use axum::{
    extract::{Path, Query, State},
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
    Json,
};
use serde::Deserialize;
use std::sync::Arc;

pub(super) async fn handle_runner_settings(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(settings): Json<RunnerSettings>,
) -> impl IntoResponse {
    let cfg = &state.config;
    match auth::verify_bearer(&headers, &cfg.jwt_secret, &cfg.jwt_audience) {
        Ok(p) if !cfg.jwt_secret.is_empty() && p.has_scope("coordinator:configure") => (),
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

pub(super) async fn handle_runner_inventory(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> impl IntoResponse {
    let cfg = &state.config;
    if cfg.jwt_secret.is_empty() {
        return forbidden("Runner inventory requires authentication").into_response();
    }
    match auth::verify_bearer(&headers, &cfg.jwt_secret, &cfg.jwt_audience) {
        Ok(p) if p.has_scope("coordinator:inventory") => (),
        Ok(_) => return forbidden("Missing inventory scope").into_response(),
        Err(e) => return e.into_response(),
    }
    let runner = cfg.runner.get();
    let apps = if cfg.runtime_backend == RuntimeBackend::Docker {
        match tokio::task::spawn_blocking(crate::runtime::local_apps::inventory).await {
            Ok(Ok(rows)) => rows,
            _ => return StatusCode::SERVICE_UNAVAILABLE.into_response(),
        }
    } else {
        vec![]
    };
    let (memory, cpu, _) = crate::runtime::workload::resource_limits();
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

#[derive(Deserialize)]
pub(super) struct SampleQuery {
    #[serde(default)]
    system: bool,
}

pub(super) async fn handle_gpu_samples(
    State(state): State<Arc<AppState>>,
    Query(query): Query<SampleQuery>,
    headers: HeaderMap,
) -> impl IntoResponse {
    let cfg = &state.config;
    if cfg.jwt_secret.is_empty() {
        return forbidden("Signed request required").into_response();
    }
    match auth::verify_bearer(&headers, &cfg.jwt_secret, &cfg.jwt_audience) {
        Ok(p) if p.has_scope("coordinator:metrics") => {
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
pub(super) async fn handle_container_stats(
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
