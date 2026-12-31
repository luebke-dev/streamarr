mod api;
mod jobs;
mod provider;
#[cfg(test)]
mod tests;
mod transfer;
mod worker;

use std::{
    env,
    net::SocketAddr,
    path::Path,
    sync::{Arc, Mutex},
};
use streamarr_downloader_common::{
    auth::ServiceAuth,
    control::RatePolicy,
    database,
    service::Downloader,
    webhooks::{WebhookClient, WebhookConfig},
};
use tokio::sync::Semaphore;

#[derive(Clone)]
struct Service {
    db: jobs::Db,
    downloader: Arc<Downloader>,
    capacity: Arc<Semaphore>,
    root: std::path::PathBuf,
}

impl Service {
    async fn open(
        db: jobs::Db,
        root: &Path,
        auth: &ServiceAuth,
    ) -> Result<Self, Box<dyn std::error::Error>> {
        let pending = jobs::init(&*database::lock(&db)?, root)?;
        let downloader = Downloader::open(&db, auth, RatePolicy::Http).await?;
        for entry in pending {
            downloader.queue.push(entry);
        }
        Ok(Self {
            db,
            downloader,
            capacity: Arc::new(Semaphore::new(1)),
            root: root.canonicalize()?,
        })
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt()
        .with_max_level(tracing_subscriber::filter::LevelFilter::WARN)
        .init();
    let auth = ServiceAuth::from_env("ytdlp")?;
    let db = Arc::new(Mutex::new(database::open(Path::new("/data/ytdlp.db"))?));
    let webhook = WebhookConfig::new(env::var("WEBHOOK_URL")?);
    let svc = Service::open(db, Path::new("/downloads"), &auth).await?;
    let hooks = WebhookClient::start(webhook, svc.db.clone(), &auth)?;
    tokio::spawn(worker::receipts(svc.clone(), hooks));
    tokio::spawn(worker::dispatch(svc.clone()));
    let address = SocketAddr::from(([0, 0, 0, 0], 3000));
    axum::serve(
        tokio::net::TcpListener::bind(address).await?,
        api::router(svc),
    )
    .with_graceful_shutdown(shutdown())
    .await?;
    Ok(())
}

async fn shutdown() {
    use tokio::signal::unix::{signal, SignalKind};
    let mut term = signal(SignalKind::terminate()).expect("termination signal");
    tokio::select! {
        _ = tokio::signal::ctrl_c() => {},
        _ = term.recv() => {},
    }
}
