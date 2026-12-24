use streamarr_downloader_common::control::DownloadControl;
mod api;
mod config;
mod db;
mod error;
mod models;
mod queue;
mod torrent;
mod webhooks;

use crate::api::AppState;
use crate::config::Config;
use crate::db::Database;
use crate::queue::priority_queue::PriorityQueue;
use crate::torrent::worker::DownloadWorker;
use crate::webhooks::client::WebhookClient;
use std::sync::Arc;
use streamarr_downloader_common::auth::ServiceAuth;
use tracing::info;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "torrent_downloader=info,tower_http=info".into()),
        )
        .init();

    let config = Config::from_env().map_err(|e| {
        eprintln!("Configuration error: {}", e);
        e
    })?;
    let auth = ServiceAuth::new(
        "torrent",
        &std::env::var("WEBHOOK_SECRET").unwrap_or_default(),
    )?;
    info!("Configuration loaded from environment");

    // Ensure directories exist
    std::fs::create_dir_all(&config.download.directory)?;

    // Initialize SQLite
    let db = Arc::new(
        Database::open(&config.download.db_path)
            .map_err(|e| format!("Failed to open database: {}", e))?,
    );
    info!("Database opened at {}", config.download.db_path.display());
    let network = db.network(&auth).await?;

    let control = Arc::new(DownloadControl::open(db.conn.clone(), None)?);
    let queue = Arc::new(PriorityQueue::new());
    for entry in db.load_pending_jobs()? {
        queue.push(entry);
    }
    let webhook_client = Arc::new(WebhookClient::new(
        config.webhooks.clone(),
        db.outbox(),
        auth.clone(),
    )?);

    tokio::spawn(webhook_client.clone().redelivery_loop());

    // Start download worker
    let worker = Arc::new(DownloadWorker::new(
        config.clone(),
        queue.clone(),
        db.clone(),
        network.clone(),
        control.clone(),
        webhook_client,
    ));
    let worker_handle = worker.clone();
    tokio::spawn(async move {
        worker_handle.run().await;
    });

    let state = AppState {
        control,
        db,
        queue,
        config: config.clone(),
        network,
    };

    let app = api::router(state, &auth).layer(tower_http::trace::TraceLayer::new_for_http());

    let addr = format!("{}:{}", config.server.host, config.server.port);
    info!("Starting server on {}", addr);

    let listener = tokio::net::TcpListener::bind(&addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}
