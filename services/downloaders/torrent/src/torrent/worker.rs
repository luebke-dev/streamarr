use crate::config::Config;
use crate::db::Database;
use crate::models::job::JobStatus;
use crate::queue::priority_queue::PriorityQueue;
use crate::torrent::engine::{TorrentEngine, TorrentHandle};
use crate::webhooks::client::{WebhookClient, WebhookEvent};
use base64::Engine;
use chrono::Utc;
use std::path::{Component, Path, PathBuf};
use std::sync::Arc;
use tracing::{error, info, warn};
use uuid::Uuid;

/// Resolve a caller-supplied destination path against the configured download
/// root. Rejects absolute paths that escape the root and any traversal
/// segments. The downloader API has no auth right now, so this is the only
/// thing keeping a hostile caller from writing outside the bind mount.
fn sanitize_destination(root: &Path, requested: Option<&str>) -> Result<PathBuf, String> {
    let root_canonical = root.canonicalize().unwrap_or_else(|_| root.to_path_buf());

    match requested {
        Some(s) if !s.is_empty() => {
            let p = Path::new(s);
            if p.is_absolute() {
                let abs_canonical = p.canonicalize().unwrap_or_else(|_| p.to_path_buf());
                if !abs_canonical.starts_with(&root_canonical) {
                    return Err(format!(
                        "destination {:?} escapes download root {:?}",
                        p, root_canonical
                    ));
                }
                Ok(abs_canonical)
            } else {
                for component in p.components() {
                    if matches!(
                        component,
                        Component::ParentDir | Component::RootDir | Component::Prefix(_)
                    ) {
                        return Err(format!("destination {:?} contains traversal components", p));
                    }
                }
                Ok(root_canonical.join(p))
            }
        }
        _ => Ok(root_canonical),
    }
}

pub struct DownloadWorker {
    config: Config,
    queue: Arc<PriorityQueue>,
    db: Arc<Database>,
    engine: Arc<TorrentEngine>,
    webhook_client: Arc<WebhookClient>,
}

impl DownloadWorker {
    pub fn new(
        config: Config,
        queue: Arc<PriorityQueue>,
        db: Arc<Database>,
        engine: Arc<TorrentEngine>,
        webhook_client: Arc<WebhookClient>,
    ) -> Self {
        Self {
            config,
            queue,
            db,
            engine,
            webhook_client,
        }
    }

    pub async fn run(self: Arc<Self>) {
        let mut active = tokio::task::JoinSet::new();
        loop {
            if let Some(slot) = self
                .queue
                .next(self.config.download.max_concurrent_jobs, true)
            {
                let worker = self.clone();
                active.spawn(async move {
                    if let Err(error) = worker.process_job(slot.job_id).await {
                        tracing::error!("Job {} storage failure: {error}", slot.job_id);
                    }
                    drop(slot);
                });
                continue;
            }
            tokio::select! {
                _ = self.queue.changed() => {}
                done = active.join_next(), if !active.is_empty() => {
                    if let Some(Err(error)) = done {
                        error!("Torrent task failed: {error}");
                    }
                }
            }
        }
    }

    async fn process_job(&self, job_id: Uuid) -> rusqlite::Result<()> {
        info!("Starting torrent download for job {}", job_id);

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

        let webhook_url = job
            .webhook_url
            .clone()
            .unwrap_or_else(|| self.webhook_client.default_url().to_string());

        let dest_dir =
            match sanitize_destination(&self.config.download.directory, job.destination.as_deref())
            {
                Ok(p) => p,
                Err(e) => {
                    self.fail_job(job_id, &format!("Invalid destination: {}", e), &webhook_url)
                        .await?;
                    return Ok(());
                }
            };

        // Add torrent to engine
        let handle = if let Some(ref magnet) = job.magnet_uri {
            self.engine.add_magnet(magnet, Some(dest_dir)).await
        } else if let Some(ref content) = job.torrent_content {
            let bytes = match base64::engine::general_purpose::STANDARD.decode(content) {
                Ok(b) => b,
                Err(e) => {
                    self.fail_job(
                        job_id,
                        &format!("Invalid base64 torrent content: {}", e),
                        &webhook_url,
                    )
                    .await?;
                    return Ok(());
                }
            };
            self.engine.add_torrent_bytes(&bytes, Some(dest_dir)).await
        } else {
            self.fail_job(
                job_id,
                "No torrent source (magnet or file) found",
                &webhook_url,
            )
            .await?;
            return Ok(());
        };

        let handle = match handle {
            Ok(h) => h,
            Err(e) => {
                self.fail_job(
                    job_id,
                    &format!("Failed to add torrent: {}", e),
                    &webhook_url,
                )
                .await?;
                return Ok(());
            }
        };

        // Poll status until complete
        let result = self.monitor_torrent(job_id, &handle, &webhook_url).await;
        if result.is_err() {
            let _ = self.engine.cancel(&handle).await;
        }
        result
    }

    async fn monitor_torrent(
        &self,
        job_id: Uuid,
        handle: &TorrentHandle,
        webhook_url: &str,
    ) -> rusqlite::Result<()> {
        let mut parked = false;
        loop {
            tokio::time::sleep(tokio::time::Duration::from_secs(1)).await;

            // Check if cancelled
            if let Some(job) = self.db.get_job(job_id)? {
                if job.status == JobStatus::Cancelled {
                    let _ = self.engine.cancel(handle).await;
                    return Ok(());
                }
            } else {
                let _ = self.engine.cancel(handle).await;
                return Ok(());
            }

            let preempted = self.queue.is_preempted(job_id);
            if preempted != parked {
                // Torrent metadata can still be initializing. Retry the
                // transition on the next poll without discarding pieces.
                match self.engine.set_preempted(handle, preempted).await {
                    Ok(()) => parked = preempted,
                    Err(e) => warn!("Could not change priority for {job_id}: {e}"),
                }
            }
            if parked {
                continue;
            }
            let status = match self.engine.get_status(handle) {
                Ok(s) => s,
                Err(e) => {
                    self.fail_job(job_id, &format!("Engine status error: {}", e), webhook_url)
                        .await?;
                    return Ok(());
                }
            };

            if let Some(ref err) = status.error {
                self.fail_job(job_id, err, webhook_url).await?;
                let _ = self.engine.cancel(handle).await;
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
                    let _ = self.engine.cancel(handle).await;

                    let dest_dir = sanitize_destination(
                        &self.config.download.directory,
                        job.destination.as_deref(),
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
                            webhook_url,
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

    async fn fail_job(
        &self,
        job_id: Uuid,
        error_msg: &str,
        webhook_url: &str,
    ) -> rusqlite::Result<()> {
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
                webhook_url,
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
