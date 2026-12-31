mod api;
mod config;
mod db;
mod downloader;
mod error;
mod models;

use crate::api::AppState;
use crate::config::Config;
use crate::db::Database;
use crate::downloader::worker::{DownloadWorker, JobStore};
use std::collections::HashMap;
use std::sync::Arc;
use streamarr_downloader_common::{
    auth::ServiceAuth,
    config::server_address,
    control::RatePolicy,
    service::Downloader,
    webhooks::{WebhookClient, WebhookConfig},
};
use tokio::sync::RwLock;
use tracing::info;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    rustls::crypto::aws_lc_rs::default_provider()
        .install_default()
        .map_err(|_| "Failed to install rustls crypto provider")?;

    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "usenet_downloader=info,tower_http=info".into()),
        )
        .init();

    let config = Config::from_env()?;
    let addr = server_address()?;
    let webhook = WebhookConfig::from_env()?;
    let auth = ServiceAuth::from_env("usenet")?;
    info!("Configuration loaded from environment");

    std::fs::create_dir_all(&config.download.directory)?;
    std::fs::create_dir_all(&config.download.temp_directory)?;

    // Open database
    let db = Arc::new(
        Database::open(&config.database_path)
            .map_err(|e| format!("Failed to open database: {}", e))?,
    );
    info!("Database opened at {}", config.database_path.display());
    let service = Downloader::open(
        &db.conn,
        &auth,
        RatePolicy::Usenet(config.download.speed_limit_kbps),
    )
    .await?;
    let jobs: JobStore = Arc::new(RwLock::new(HashMap::new()));
    let webhook_client = WebhookClient::start(webhook, db.conn.clone(), &auth)?;

    // Restore pending jobs from DB
    let pending_jobs = db
        .load_pending_jobs()
        .map_err(|e| format!("Failed to load pending jobs: {}", e))?;

    if !pending_jobs.is_empty() {
        info!(
            "Restoring {} pending jobs from database",
            pending_jobs.len()
        );
        let mut job_map = jobs.write().await;
        for job in pending_jobs {
            let entry = job.entry();
            job_map.insert(job.id, job);
            service.queue.push(entry);
        }
    }

    let state = AppState {
        provider: config.usenet.clone(),
        jobs: jobs.clone(),
        db: db.clone(),
        service: service.clone(),
    };
    let worker = DownloadWorker::new(config, service, jobs, db, webhook_client);
    tokio::spawn(worker.run());

    let app = api::router(state).layer(tower_http::trace::TraceLayer::new_for_http());

    info!("Starting server on {}", addr);

    let listener = tokio::net::TcpListener::bind(&addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}
