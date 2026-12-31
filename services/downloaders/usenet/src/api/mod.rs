mod jobs;

use crate::{
    config::UsenetConfig,
    db::Database,
    downloader::worker::{JobStore, ProviderPool},
};
use axum::{
    extract::State,
    routing::{get, post},
    Json, Router,
};
use serde_json::{json, Value};
use std::sync::Arc;
use streamarr_downloader_common::service::Downloader;

#[derive(Clone)]
pub struct AppState {
    pub provider: UsenetConfig,
    pub jobs: JobStore,
    pub db: Arc<Database>,
    pub service: Arc<Downloader<ProviderPool>>,
}

async fn health(State(provider): State<UsenetConfig>) -> Json<Value> {
    Json(json!({ "status": "ok", "configured": provider.provider().is_some() }))
}

pub fn router(state: AppState) -> Router {
    let service = state.service.clone();
    let probe = get(health).with_state(state.provider.clone());
    let jobs = Router::new()
        .route("/api/jobs", get(jobs::list_jobs).post(jobs::create_job))
        .route(
            "/api/jobs/{id}",
            get(jobs::get_job).delete(jobs::cancel_job),
        )
        .route("/api/jobs/{id}/pause", post(jobs::pause_job))
        .route("/api/jobs/{id}/resume", post(jobs::resume_job))
        .route("/api/jobs/{id}/promote", post(jobs::promote_job))
        .with_state(state);
    service.router(jobs, probe)
}
