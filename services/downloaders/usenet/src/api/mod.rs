pub mod health;
pub mod jobs;

use crate::db::Database;
use crate::downloader::control::DownloadControl;
use crate::downloader::worker::JobStore;
use crate::queue::priority_queue::PriorityQueue;
use axum::routing::{delete, get, post};
use axum::Router;
use std::sync::Arc;
use streamarr_downloader_common::auth::ServiceAuth;

pub type DownloadNetwork =
    streamarr_downloader_common::vpn::Network<crate::downloader::worker::ProviderPool>;

#[derive(Clone)]
pub struct AppState {
    pub provider: crate::config::UsenetConfig,
    pub jobs: JobStore,
    pub queue: Arc<PriorityQueue>,
    pub db: Arc<Database>,
    pub control: Arc<DownloadControl>,
    pub network: DownloadNetwork,
}

pub fn router(state: AppState, auth: &ServiceAuth) -> Router {
    let vpn = state.network.private_routes();
    let private = Router::new()
        .route("/api/jobs", post(jobs::create_job))
        .route("/api/jobs", get(jobs::list_jobs))
        .route("/api/jobs/{id}", get(jobs::get_job))
        .route("/api/jobs/{id}", delete(jobs::cancel_job))
        .route("/api/jobs/{id}/pause", post(jobs::pause_job))
        .route("/api/jobs/{id}/resume", post(jobs::resume_job))
        .route("/api/jobs/{id}/promote", post(jobs::promote_job))
        .route("/api/control", get(jobs::get_control))
        .route("/api/control/pause", post(jobs::pause_all))
        .route("/api/control/resume", post(jobs::resume_all))
        .route("/api/control/speedlimit", post(jobs::set_speed_limit))
        .with_state(state.clone());
    let health = Router::new()
        .route("/api/health", get(health::health))
        .with_state(state);
    auth.protect(private.merge(vpn)).merge(health)
}
