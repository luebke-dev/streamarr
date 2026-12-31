use super::discovery::Discovery;
use super::output::Output;
use crate::config::TorrentConfig;
use crate::error::AppError;
use crate::models::job::TorrentSource;
use base64::Engine;
use librqbit::{AddTorrent, AddTorrentResponse, Session, SessionOptions, TorrentStatsState};
use librqbit::{ConnectionOptions, ListenerOptions};
use std::path::PathBuf;
use std::sync::Arc;
use streamarr_downloader_common::vpn::Proxy;

pub struct TorrentEngine {
    session: Arc<Session>,
    discovery: Option<Discovery>,
}

pub struct TorrentHandle {
    pub id: usize,
}

pub struct TorrentStatus {
    pub checking: bool,
    pub progress: f64,
    pub total_bytes: u64,
    pub downloaded_bytes: u64,
    pub uploaded_bytes: u64,
    pub download_speed: u64,
    pub upload_speed: u64,
    pub peers_connected: u32,
    pub seeds_connected: u32,
    pub finished: bool,
    pub error: Option<String>,
}

impl TorrentEngine {
    pub async fn new(
        download_dir: PathBuf,
        config: TorrentConfig,
        proxy: Option<Arc<Proxy>>,
    ) -> Result<Self, AppError> {
        if let Some(proxy) = proxy {
            // rqbit's SOCKS transport covers outgoing TCP and HTTP only.
            // Nothing that can independently bind, discover or dial is enabled.
            let opts = SessionOptions {
                dht: None,
                listen: None,
                disable_local_service_discovery: true,
                connect: Some(ConnectionOptions {
                    enable_tcp: false,
                    proxy_url: Some(proxy.url()),
                    ..Default::default()
                }),
                ..Default::default()
            };
            let session = Session::new_with_opts(download_dir, opts)
                .await
                .map_err(|_| AppError::Unavailable)?;
            let discovery = Some(Discovery::start(&proxy, config.enable_dht)?);
            return Ok(Self { session, discovery });
        }

        let last = config.listen_port.saturating_add(9);
        for port in config.listen_port..=last {
            let opts = SessionOptions {
                dht: config.enable_dht.then(Default::default),
                listen: Some(ListenerOptions {
                    listen_addr: ([0, 0, 0, 0], port).into(),
                    ..Default::default()
                }),
                disable_local_service_discovery: true,
                ..Default::default()
            };
            match Session::new_with_opts(download_dir.clone(), opts).await {
                Ok(session) => {
                    return Ok(Self {
                        session,
                        discovery: None,
                    })
                }
                Err(err)
                    if port < last
                        && err.chain().any(|e| {
                            e.downcast_ref::<std::io::Error>()
                                .is_some_and(|e| e.kind() == std::io::ErrorKind::AddrInUse)
                        }) =>
                {
                    continue
                }
                Err(err) => {
                    return Err(AppError::Engine(format!("Failed to create session: {err}")))
                }
            }
        }
        Err(AppError::Unavailable)
    }

    /// One limit for all peers and torrents. Attach before admitting any
    /// job, including after a WireGuard profile replaces the runtime.
    pub fn follow_limit(
        &self,
        runtime: &tokio::runtime::Handle,
        mut rate: tokio::sync::watch::Receiver<u64>,
    ) {
        let apply = |session: &Session, kib: u64| {
            session
                .ratelimits
                .set_download_bps(std::num::NonZeroU32::new((kib * 1024) as u32));
        };
        apply(&self.session, *rate.borrow_and_update());
        let session = Arc::downgrade(&self.session);
        runtime.spawn(async move {
            while rate.changed().await.is_ok() {
                let Some(session) = session.upgrade() else {
                    break;
                };
                apply(&session, *rate.borrow_and_update());
            }
        });
    }

    pub fn live_peers(&self) -> usize {
        self.session.stats_snapshot().peers.live as usize
    }

    pub async fn stop(&self) {
        self.session.stop().await;
    }

    pub(super) async fn attach(
        &self,
        source: &TorrentSource,
        output: &Output,
    ) -> Result<TorrentHandle, AppError> {
        match source {
            TorrentSource::Magnet(uri) => {
                let uri = match &self.discovery {
                    Some(discovery) => discovery.magnet(uri)?,
                    None => uri.clone(),
                };
                self.add(AddTorrent::from_url(uri), output).await
            }
            TorrentSource::Metadata(content) => {
                let bytes = base64::engine::general_purpose::STANDARD
                    .decode(content)
                    .map_err(|_| AppError::InvalidTorrent("Invalid stored metadata".into()))?;
                self.add_torrent_bytes(&bytes, output).await
            }
        }
    }

    async fn add_torrent_bytes(
        &self,
        bytes: &[u8],
        output: &Output,
    ) -> Result<TorrentHandle, AppError> {
        let bytes = match &self.discovery {
            Some(discovery) => discovery.torrent(bytes)?,
            None => bytes.to_vec(),
        };
        self.add(AddTorrent::from_bytes(bytes), output).await
    }

    async fn add(
        &self,
        source: AddTorrent<'_>,
        output: &Output,
    ) -> Result<TorrentHandle, AppError> {
        let response = self
            .session
            .add_torrent(source, Some(output.options()))
            .await
            .map_err(|_| AppError::Engine("Failed to add torrent".into()))?;
        let id = match response {
            AddTorrentResponse::Added(id, _) => id,
            // Sharing a handle would let one job stop the other or import
            // files belonging to a different destination.
            AddTorrentResponse::AlreadyManaged(_, _) => {
                return Err(AppError::Engine(
                    "Torrent already active in another job".into(),
                ));
            }
            AddTorrentResponse::ListOnly(_) => {
                return Err(AppError::Engine(
                    "Torrent returned list-only response".to_string(),
                ));
            }
        };

        Ok(TorrentHandle { id })
    }

    pub fn get_status(&self, handle: &TorrentHandle) -> Result<TorrentStatus, AppError> {
        let managed = self
            .session
            .get(handle.id.into())
            .ok_or_else(|| AppError::Engine("Torrent not found in session".to_string()))?;

        let stats = managed.stats();

        let (download_speed, upload_speed, peers, seeds) = stats
            .live
            .as_ref()
            .map(|live| {
                // Speed.mbps is f64 megabits per second -> convert to bytes/sec
                let dl = (live.download_speed.mbps * 125_000.0) as u64;
                let ul = (live.upload_speed.mbps * 125_000.0) as u64;
                let p = live.snapshot.peer_stats.live;
                let s = live.snapshot.peer_stats.seen;
                (dl, ul, p, s)
            })
            .unwrap_or((0, 0, 0, 0));

        let progress = if stats.total_bytes > 0 {
            (stats.progress_bytes as f64 / stats.total_bytes as f64) * 100.0
        } else {
            0.0
        };

        Ok(TorrentStatus {
            checking: matches!(stats.state, TorrentStatsState::Initializing { .. }),
            progress,
            total_bytes: stats.total_bytes,
            downloaded_bytes: stats.progress_bytes,
            uploaded_bytes: stats.uploaded_bytes,
            download_speed,
            upload_speed,
            peers_connected: peers,
            seeds_connected: seeds,
            finished: stats.finished,
            error: stats.error.clone(),
        })
    }

    pub async fn set_preempted(
        &self,
        handle: &TorrentHandle,
        parked: bool,
    ) -> Result<(), AppError> {
        let managed = self
            .session
            .get(handle.id.into())
            .ok_or_else(|| AppError::Engine("Torrent not found in session".into()))?;
        if managed.is_paused() == parked {
            return Ok(());
        }
        let result = if parked {
            self.session.pause(&managed).await
        } else {
            self.session.unpause(&managed).await
        };
        result.map_err(|e| AppError::Engine(format!("Changing torrent state: {e}")))
    }

    pub async fn detach(&self, handle: &TorrentHandle) -> Result<(), AppError> {
        self.session
            .delete(handle.id.into(), false)
            .await
            .map_err(|e| AppError::Engine(format!("Failed to detach torrent: {}", e)))?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{num::NonZeroU32, time::Duration};

    async fn isolated() -> TorrentEngine {
        let session = Session::new_with_opts(
            std::env::temp_dir(),
            SessionOptions {
                listen: None,
                dht: None,
                disable_local_service_discovery: true,
                ..Default::default()
            },
        )
        .await
        .unwrap();
        TorrentEngine {
            session,
            discovery: None,
        }
    }

    #[tokio::test]
    async fn detaching_and_reopening_rechecks_only_this_jobs_pieces() {
        use crate::models::job::Job;
        use librqbit::{create_torrent, spawn_utils::BlockingSpawner, CreateTorrentOptions};
        use tokio::fs;

        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        fs::create_dir(&root).await.unwrap();
        let file = root.join("sample.bin");
        const PIECE: usize = 16384;
        let bytes = vec![b'a'; 2 * PIECE];
        fs::write(&file, &bytes).await.unwrap();
        let metadata = create_torrent(
            &file,
            CreateTorrentOptions {
                piece_length: Some(PIECE as u32),
                ..Default::default()
            },
            &BlockingSpawner::new(1),
        )
        .await
        .unwrap()
        .as_bytes()
        .unwrap();

        let engine = isolated().await;
        let mut job = Job::new(serde_json::from_str("{}").unwrap(), "test".into(), None);
        let fresh = Output::prepare(&root, &job).await.unwrap();
        let first = engine.add_torrent_bytes(&metadata, &fresh).await.unwrap();
        let initialized = |handle: &TorrentHandle| {
            let item = engine.session.get(handle.id.into()).unwrap();
            tokio::time::timeout(Duration::from_secs(5), async move {
                item.wait_until_initialized().await.unwrap()
            })
        };
        initialized(&first).await.unwrap();
        assert_eq!(engine.get_status(&first).unwrap().downloaded_bytes, 0);
        // An identical info hash must never give another job this handle.
        assert!(engine.add_torrent_bytes(&metadata, &fresh).await.is_err());
        engine.detach(&first).await.unwrap();
        assert_eq!(engine.session.with_torrents(|items| items.count()), 0);

        let partial = fresh.path.join("sample.bin");
        assert!(partial.is_file());
        let mut partial_bytes = bytes.clone();
        partial_bytes[PIECE..].fill(0);
        fs::write(&partial, &partial_bytes).await.unwrap();
        job.started_at = Some(chrono::Utc::now());
        job.destination = Some(fresh.path.to_string_lossy().into_owned());
        let resume = Output::prepare(&root, &job).await.unwrap();
        let second = engine.add_torrent_bytes(&metadata, &resume).await.unwrap();
        initialized(&second).await.unwrap();
        let status = engine.get_status(&second).unwrap();
        assert_eq!(status.downloaded_bytes, PIECE as u64);
        assert_eq!(status.progress, 50.0);
        engine.detach(&second).await.unwrap();
        engine.stop().await;
        assert_eq!(fs::read(partial).await.unwrap(), partial_bytes);
        assert_eq!(fs::read(file).await.unwrap(), bytes);
        fs::remove_dir_all(&root).await.unwrap();
    }

    #[tokio::test]
    async fn applies_rate_before_jobs_and_updates_the_running_session() {
        let engine = isolated().await;
        let (tx, rx) = tokio::sync::watch::channel(16);
        let limits = &engine.session.ratelimits;
        let rate = || limits.get_download_bps().map(NonZeroU32::get).unwrap_or(0);
        engine.follow_limit(&tokio::runtime::Handle::current(), rx);
        assert_eq!(rate(), 16 * 1024);
        let chunk = NonZeroU32::new(16 * 1024).unwrap();
        limits.prepare_for_download(chunk).await.unwrap();
        assert!(tokio::time::timeout(
            Duration::from_millis(20),
            limits.prepare_for_download(chunk)
        )
        .await
        .is_err());
        for kib in [1024, 0] {
            tx.send_replace(kib);
            tokio::time::timeout(Duration::from_secs(2), async {
                while u64::from(rate()) != kib * 1024 {
                    tokio::task::yield_now().await;
                }
            })
            .await
            .unwrap();
            assert!(limits.get_upload_bps().is_none());
        }
    }
}
