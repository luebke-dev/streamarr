//! Each network policy owns a single rqbit session. rqbit spawns autonomous
//! discovery tasks. Join its entire runtime before committing a policy change
//! so even a late timer from a direct session cannot outlive that policy.
use super::engine::TorrentEngine;
use crate::{config::Config, error::AppError};
use std::sync::Arc;
use streamarr_downloader_common::vpn::{Access, Resources};
use tokio::{
    runtime::{Builder, Handle, Runtime},
    sync::OnceCell,
};

#[derive(Default)]
pub struct Sessions {
    runtime: OnceCell<Runtime>,
    engine: OnceCell<Arc<TorrentEngine>>,
}

impl Drop for Sessions {
    fn drop(&mut self) {
        // Process shutdown, including init failures. Changes to live network
        // policy always go through the synchronous drain in shutdown().
        if let Some(rt) = self.runtime.take() {
            rt.shutdown_background();
        }
    }
}

impl Resources for Sessions {
    // Each transfer holds a network lease until its handle is detached.
    // Between transfers the discovery runtime can be retired with the old tunnel.
    const RECONNECT_STALE_TUNNEL: bool = true;

    fn connections(&self) -> usize {
        self.engine.get().map_or(0, |engine| engine.live_peers())
    }

    async fn shutdown(&mut self) {
        if let Some(rt) = self.runtime.take() {
            if let Some(engine) = self.engine.take() {
                engine.stop().await;
            }
            // Dropping a Tokio runtime blocks until its worker threads exit.
            tokio::task::spawn_blocking(move || drop(rt))
                .await
                .expect("join torrent runtime");
        }
    }
}

impl Sessions {
    pub async fn get(
        &self,
        config: &Config,
        access: &Access<Self>,
        control: &streamarr_downloader_common::control::DownloadControl,
    ) -> Result<(Handle, Arc<TorrentEngine>), AppError> {
        let proxy = access.proxy()?.cloned();
        let rt = self
            .runtime
            .get_or_try_init(|| async {
                Builder::new_multi_thread()
                    .worker_threads(2)
                    .thread_name("torrent")
                    .enable_all()
                    .build()
            })
            .await?;
        let engine = self
            .engine
            .get_or_try_init(|| async {
                let job = TorrentEngine::new(
                    config.download.directory.clone(),
                    config.torrent.clone(),
                    proxy,
                );
                let engine = rt
                    .spawn(job)
                    .await
                    .map_err(|_| AppError::Engine("Torrent runtime unavailable".into()))??;
                engine.follow_limit(rt.handle(), control.rate_updates());
                Ok::<_, AppError>(Arc::new(engine))
            })
            .await?;
        Ok((rt.handle().clone(), engine.clone()))
    }
}
