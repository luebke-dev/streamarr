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
    control::{DownloadControl, RatePolicy},
    database,
    queue::PriorityQueue,
    vpn::Network,
    webhooks::{WebhookClient, WebhookConfig},
    Outbox,
};
use tokio::sync::Semaphore;

#[derive(Clone)]
struct Service {
    db: jobs::Db,
    control: Arc<DownloadControl>,
    queue: Arc<PriorityQueue>,
    network: Network,
    capacity: Arc<Semaphore>,
    root: std::path::PathBuf,
}

impl Service {
    async fn open(
        db: jobs::Db,
        root: &Path,
        auth: &ServiceAuth,
    ) -> Result<Self, Box<dyn std::error::Error>> {
        let queue = Arc::new(PriorityQueue::new());
        jobs::init(&*database::lock(&db)?, &queue, root)?;
        let control = Arc::new(DownloadControl::open(db.clone(), RatePolicy::Http)?);
        let network = Network::open(db.clone(), auth).await?;
        Ok(Self {
            db,
            control,
            queue,
            network,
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
    let auth = ServiceAuth::new("ytdlp", &env::var("WEBHOOK_SECRET").unwrap_or_default())?;
    let db = Arc::new(Mutex::new(database::open(Path::new("/data/ytdlp.db"))?));
    let hooks = Arc::new(WebhookClient::new(
        WebhookConfig {
            url: env::var("WEBHOOK_URL")?,
            timeout_secs: 10,
            max_retries: 3,
        },
        Outbox::new(db.clone()),
        auth.clone(),
    )?);
    let svc = Service::open(db, Path::new("/downloads"), &auth).await?;
    tokio::spawn(hooks.clone().redelivery_loop());
    tokio::spawn(worker::receipts(svc.clone(), hooks));
    tokio::spawn(worker::dispatch(svc.clone()));
    let address = SocketAddr::from(([0, 0, 0, 0], 3000));
    axum::serve(
        tokio::net::TcpListener::bind(address).await?,
        api::router(svc, &auth),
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
