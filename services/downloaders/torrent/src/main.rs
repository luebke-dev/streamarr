mod api;
mod config;
mod db;
mod error;
mod models;
mod torrent;

use crate::api::AppState;
use crate::config::Config;
use crate::db::Database;
use crate::torrent::worker::DownloadWorker;
use std::sync::Arc;
use streamarr_downloader_common::{
    auth::ServiceAuth,
    config::server_address,
    control::RatePolicy,
    service::Downloader,
    webhooks::{WebhookClient, WebhookConfig},
};
use tracing::info;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "torrent_downloader=info,tower_http=info".into()),
        )
        .init();

    let config = Config::from_env()?;
    let addr = server_address()?;
    let webhook = WebhookConfig::from_env()?;
    let auth = ServiceAuth::from_env("torrent")?;
    info!("Configuration loaded from environment");

    // Ensure directories exist
    std::fs::create_dir_all(&config.download.directory)?;

    // Initialize SQLite
    let db = Arc::new(
        Database::open(&config.download.db_path)
            .map_err(|e| format!("Failed to open database: {}", e))?,
    );
    info!("Database opened at {}", config.download.db_path.display());
    let service = Downloader::open(&db.conn, &auth, RatePolicy::Torrent).await?;
    for entry in db.load_pending_jobs()? {
        service.queue.push(entry);
    }

    let webhook_client = WebhookClient::start(webhook, db.conn.clone(), &auth)?;

    let worker = Arc::new(DownloadWorker::new(
        config,
        service.clone(),
        db.clone(),
        webhook_client,
    ));
    tokio::spawn(worker.run());

    let state = AppState { service, db };
    let app = api::router(state).layer(tower_http::trace::TraceLayer::new_for_http());

    info!("Starting server on {}", addr);

    let listener = tokio::net::TcpListener::bind(&addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}
