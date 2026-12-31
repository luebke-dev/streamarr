mod jobs;

use crate::{db::Database, torrent::sessions::Sessions};
use axum::{
    routing::{get, post},
    Router,
};
use std::sync::Arc;
use streamarr_downloader_common::service::{health, Downloader};

#[derive(Clone)]
pub struct AppState {
    pub db: Arc<Database>,
    pub service: Arc<Downloader<Sessions>>,
}

pub fn router(state: AppState) -> Router {
    let service = state.service.clone();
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
    service.router(jobs, get(health))
}
