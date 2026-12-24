use super::discovery::Discovery;
use crate::config::TorrentConfig;
use crate::error::AppError;
use librqbit::{AddTorrent, AddTorrentOptions, AddTorrentResponse, Session, SessionOptions};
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

    pub fn live_peers(&self) -> usize {
        self.session.stats_snapshot().peers.live as usize
    }

    pub async fn stop(&self) {
        self.session.stop().await;
    }

    pub async fn add_magnet(
        &self,
        magnet_uri: &str,
        dest: Option<PathBuf>,
    ) -> Result<TorrentHandle, AppError> {
        let uri = match &self.discovery {
            Some(discovery) => discovery.magnet(magnet_uri)?,
            None => magnet_uri.to_owned(),
        };
        self.add(AddTorrent::from_url(uri), dest).await
    }

    pub async fn add_torrent_bytes(
        &self,
        bytes: &[u8],
        dest: Option<PathBuf>,
    ) -> Result<TorrentHandle, AppError> {
        let bytes = match &self.discovery {
            Some(discovery) => discovery.torrent(bytes)?,
            None => bytes.to_vec(),
        };
        self.add(AddTorrent::from_bytes(bytes), dest).await
    }

    async fn add(
        &self,
        source: AddTorrent<'_>,
        dest: Option<PathBuf>,
    ) -> Result<TorrentHandle, AppError> {
        let opts = dest.map(|d| AddTorrentOptions {
            output_folder: Some(d.to_string_lossy().to_string()),
            ..Default::default()
        });
        let response = self
            .session
            .add_torrent(source, opts)
            .await
            .map_err(|_| AppError::Engine("Failed to add torrent".into()))?;
        let id = match response {
            AddTorrentResponse::Added(id, _) => id,
            AddTorrentResponse::AlreadyManaged(id, _) => id,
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

    pub async fn cancel(&self, handle: &TorrentHandle) -> Result<(), AppError> {
        self.session
            .delete(handle.id.into(), false)
            .await
            .map_err(|e| AppError::Engine(format!("Failed to cancel torrent: {}", e)))?;
        Ok(())
    }
}
