use crate::api::DownloadNetwork;
use crate::config::Config;
use crate::db::Database;
use crate::models::job::JobStatus;
use crate::queue::priority_queue::PriorityQueue;
use crate::torrent::engine::{TorrentEngine, TorrentHandle};
use crate::webhooks::client::{WebhookClient, WebhookEvent};
use base64::Engine;
use chrono::Utc;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use streamarr_downloader_common::{control::DownloadControl, destination};
use tracing::{error, info, warn};
use uuid::Uuid;

pub struct DownloadWorker {
    config: Config,
    queue: Arc<PriorityQueue>,
    db: Arc<Database>,
    network: DownloadNetwork,
    control: Arc<DownloadControl>,
    webhook_client: Arc<WebhookClient>,
}

impl DownloadWorker {
    pub fn new(
        config: Config,
        queue: Arc<PriorityQueue>,
        db: Arc<Database>,
        network: DownloadNetwork,
        control: Arc<DownloadControl>,
        webhook_client: Arc<WebhookClient>,
    ) -> Self {
        Self {
            config,
            queue,
            db,
            network,
            control,
            webhook_client,
        }
    }

    pub async fn run(self: Arc<Self>) {
        let mut active = tokio::task::JoinSet::new();
        loop {
            self.control.wait_if_paused().await;
            let access = self.network.acquire().await;
            let pending = !self.queue.is_empty();
            if pending && access.ready() && !self.control.is_paused() {
                let (runtime, engine) = match access
                    .resources
                    .get(&self.config, &access, &self.control)
                    .await
                {
                    Ok(engine) => engine,
                    Err(err) => {
                        warn!("Torrent engine unavailable, leaving jobs queued: {err}");
                        drop(access);
                        tokio::time::sleep(std::time::Duration::from_secs(3)).await;
                        continue;
                    }
                };
                if let Some(slot) = self.queue.next(
                    self.config.download.max_concurrent_jobs,
                    !self.control.is_paused(),
                ) {
                    let worker = self.clone();
                    let task = runtime.spawn(async move {
                        let _network_lease = access;
                        if let Err(error) = worker.process_job(slot.job_id, &engine).await {
                            error!("Job {} storage failure: {error}", slot.job_id);
                        }
                        drop(slot);
                    });
                    active.spawn(async move {
                        if let Err(err) = task.await {
                            error!("Torrent task failed: {err}");
                        }
                    });
                    continue;
                }
            } else {
                // Reconcile priorities for transfers already in progress.
                self.queue
                    .next(self.config.download.max_concurrent_jobs, false);
            }
            drop(access);
            tokio::select! {
                _ = tokio::time::sleep(std::time::Duration::from_secs(1)), if pending => {}
                _ = self.queue.changed() => {}
                done = active.join_next(), if !active.is_empty() => {
                    if let Some(Err(error)) = done {
                        error!("Torrent task failed: {error}");
                    }
                }
            }
        }
    }

    async fn process_job(&self, job_id: Uuid, engine: &TorrentEngine) -> rusqlite::Result<()> {
        info!("Starting torrent download for job {}", job_id);

        self.control.wait_if_paused().await;
        let mut job = match self.db.get_job(job_id)? {
            Some(j) => j,
            None => {
                warn!("Job {} not found, skipping", job_id);
                return Ok(());
            }
        };

        if job.status != JobStatus::Queued {
            return Ok(());
        }

        // Mark as downloading
        job.status = JobStatus::Downloading;
        job.started_at = Some(Utc::now());
        self.db.update_job(&job)?;

        let dest_dir = match destination::resolve(
            &self.config.download.directory,
            job.destination.as_deref(),
            None,
        ) {
            Ok(p) => p,
            Err(e) => {
                self.fail_job(job_id, &format!("Invalid destination: {}", e))
                    .await?;
                return Ok(());
            }
        };

        // Add torrent to engine
        let handle = if let Some(ref magnet) = job.magnet_uri {
            // A magnet waiting for its first peer has no rqbit handle to
            // pause yet. Drop the lookup and restart it only on resume.
            'lookup: loop {
                self.control.wait_if_paused().await;
                if self
                    .db
                    .get_job(job_id)?
                    .is_none_or(|j| j.status == JobStatus::Cancelled)
                {
                    return Ok(());
                }
                let metadata = engine.add_magnet(magnet, Some(dest_dir.clone()));
                tokio::pin!(metadata);
                loop {
                    tokio::select! {
                        biased;
                        result = &mut metadata => break 'lookup result,
                        _ = self.control.wait_for_pause() => continue 'lookup,
                        _ = tokio::time::sleep(std::time::Duration::from_secs(1)) => {
                            if self.db.get_job(job_id)?.is_none_or(|j| j.status == JobStatus::Cancelled) {
                                return Ok(());
                            }
                        }
                    }
                }
            }
        } else if let Some(ref content) = job.torrent_content {
            let bytes = match base64::engine::general_purpose::STANDARD.decode(content) {
                Ok(b) => b,
                Err(e) => {
                    self.fail_job(job_id, &format!("Invalid base64 torrent content: {}", e))
                        .await?;
                    return Ok(());
                }
            };
            engine.add_torrent_bytes(&bytes, Some(dest_dir)).await
        } else {
            self.fail_job(job_id, "No torrent source (magnet or file) found")
                .await?;
            return Ok(());
        };

        let handle = match handle {
            Ok(h) => h,
            Err(e) => {
                self.fail_job(job_id, &format!("Failed to add torrent: {}", e))
                    .await?;
                return Ok(());
            }
        };

        // Poll status until complete
        let result = self.monitor_torrent(job_id, &handle, engine).await;
        if result.is_err() {
            let _ = engine.cancel(&handle).await;
        }
        result
    }

    async fn monitor_torrent(
        &self,
        job_id: Uuid,
        handle: &TorrentHandle,
        engine: &TorrentEngine,
    ) -> rusqlite::Result<()> {
        let mut parked = false;
        loop {
            // React immediately to a queue pause/resume, even for seeders.
            // Keep polling while parked so cancellation still releases the slot.
            tokio::select! {
                _ = tokio::time::sleep(tokio::time::Duration::from_secs(1)) => {}
                _ = self.control.wait_for_pause(), if !parked && !self.control.is_paused() => {}
                _ = self.control.wait_if_paused(), if parked && self.control.is_paused() => {}
            }

            // Check if cancelled
            if let Some(job) = self.db.get_job(job_id)? {
                if job.status == JobStatus::Cancelled {
                    let _ = engine.cancel(handle).await;
                    return Ok(());
                }
            } else {
                let _ = engine.cancel(handle).await;
                return Ok(());
            }

            let preempted = self.control.is_paused() || self.queue.is_preempted(job_id);
            if preempted != parked {
                // Torrent metadata can still be initializing. Retry the
                // transition on the next poll without discarding pieces.
                match engine.set_preempted(handle, preempted).await {
                    Ok(()) => parked = preempted,
                    Err(e) => warn!("Could not change priority for {job_id}: {e}"),
                }
            }
            if parked || preempted {
                continue;
            }
            let status = match engine.get_status(handle) {
                Ok(s) => s,
                Err(e) => {
                    self.fail_job(job_id, &format!("Engine status error: {}", e))
                        .await?;
                    return Ok(());
                }
            };

            if let Some(ref err) = status.error {
                self.fail_job(job_id, err).await?;
                let _ = engine.cancel(handle).await;
                return Ok(());
            }

            // Update job in database
            if let Some(mut job) = self.db.get_job(job_id)? {
                job.progress = status.progress;
                job.total_bytes = status.total_bytes;
                job.downloaded_bytes = status.downloaded_bytes;
                job.uploaded_bytes = status.uploaded_bytes;
                job.download_speed = status.download_speed;
                job.upload_speed = status.upload_speed;
                job.peers_connected = status.peers_connected;
                job.seeds_connected = status.seeds_connected;

                if status.finished && job.status == JobStatus::Downloading {
                    let seed_ratio = self.config.torrent.seed_ratio;
                    if seed_ratio > 0.0 {
                        job.status = JobStatus::Seeding;
                        self.queue.seeding(job_id);
                    } else {
                        job.status = JobStatus::Completed;
                        job.completed_at = Some(Utc::now());
                        job.progress = 100.0;
                    }
                }

                // Check seed ratio
                if job.status == JobStatus::Seeding && status.total_bytes > 0 {
                    let ratio = status.uploaded_bytes as f64 / status.total_bytes as f64;
                    if ratio >= self.config.torrent.seed_ratio {
                        job.status = JobStatus::Completed;
                        job.completed_at = Some(Utc::now());
                    }
                }

                self.db.update_job(&job)?;

                if job.status == JobStatus::Completed {
                    let _ = engine.cancel(handle).await;

                    let dest_dir = destination::resolve(
                        &self.config.download.directory,
                        job.destination.as_deref(),
                        None,
                    )
                    .ok();
                    let mut files: Vec<String> = Vec::new();
                    let output_path = if let Some(dir) = &dest_dir {
                        if let Err(e) = Self::extract_archives(dir).await {
                            warn!("Job {} archive extraction failed: {}", job_id, e);
                        }
                        if let Ok(mut rd) = tokio::fs::read_dir(dir).await {
                            while let Ok(Some(entry)) = rd.next_entry().await {
                                if let Ok(ft) = entry.file_type().await {
                                    if ft.is_file() {
                                        files
                                            .push(entry.file_name().to_string_lossy().into_owned());
                                    }
                                }
                            }
                        }
                        Some(dir.to_string_lossy().into_owned())
                    } else {
                        None
                    };

                    info!("Job {} completed successfully", job_id);
                    self.webhook_client
                        .send_terminal(
                            WebhookEvent::JobCompleted,
                            job_id,
                            &job.name,
                            &job.category,
                            &job.destination,
                            output_path,
                            files,
                            None,
                        )
                        .await;
                    return Ok(());
                }
            }
        }
    }

    async fn fail_job(&self, job_id: Uuid, error_msg: &str) -> rusqlite::Result<()> {
        error!("Job {} failed: {}", job_id, error_msg);

        let (name, category, destination) = {
            if let Some(mut job) = self.db.get_job(job_id)? {
                job.status = JobStatus::Failed;
                job.error = Some(error_msg.to_string());
                job.completed_at = Some(Utc::now());
                self.db.update_job(&job)?;
                (job.name, job.category, job.destination)
            } else {
                return Ok(());
            }
        };

        self.webhook_client
            .send_terminal(
                WebhookEvent::JobFailed,
                job_id,
                &name,
                &category,
                &destination,
                None,
                Vec::new(),
                Some(error_msg.to_string()),
            )
            .await;
        Ok(())
    }

    /// Walk `dir` up to two levels deep and extract any .zip/.rar archives in
    /// place via `7z`. Archives are removed after successful extraction so the
    /// importer only sees the unpacked files.
    async fn extract_archives(dir: &Path) -> Result<(), String> {
        let archives = Self::find_archives(dir, 2).await;
        if archives.is_empty() {
            return Ok(());
        }

        for archive in archives {
            let parent = match archive.parent() {
                Some(p) => p.to_path_buf(),
                None => continue,
            };
            info!("Extracting archive: {}", archive.display());
            let mut cmd = tokio::process::Command::new("7z");
            cmd.args(["x", "-y", "-bd"]);
            cmd.arg(format!("-o{}", parent.display()));
            cmd.arg(&archive);
            let output = cmd
                .output()
                .await
                .map_err(|e| format!("Failed to execute 7z: {}", e))?;

            if !output.status.success() {
                let stderr = String::from_utf8_lossy(&output.stderr);
                let stdout = String::from_utf8_lossy(&output.stdout);
                return Err(format!(
                    "Extraction of {} failed: {} {}",
                    archive.display(),
                    stdout.trim(),
                    stderr.trim()
                ));
            }

            let _ = tokio::fs::remove_file(&archive).await;
        }

        Ok(())
    }

    async fn find_archives(dir: &Path, depth: usize) -> Vec<PathBuf> {
        let mut found = Vec::new();
        let Ok(mut read_dir) = tokio::fs::read_dir(dir).await else {
            return found;
        };
        while let Ok(Some(entry)) = read_dir.next_entry().await {
            let path = entry.path();
            let file_type = match entry.file_type().await {
                Ok(t) => t,
                Err(_) => continue,
            };
            if file_type.is_file() {
                let lower = entry.file_name().to_string_lossy().to_lowercase();
                if lower.ends_with(".zip") || lower.ends_with(".rar") {
                    found.push(path);
                }
            } else if file_type.is_dir() && depth > 0 {
                let nested = Box::pin(Self::find_archives(&path, depth - 1)).await;
                found.extend(nested);
            }
        }
        found
    }
}
