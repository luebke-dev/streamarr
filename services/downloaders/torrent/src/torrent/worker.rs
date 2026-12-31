use super::output::Output;
use crate::config::Config;
use crate::db::Database;
use crate::models::job::{Job, JobStatus};
use crate::torrent::engine::{TorrentEngine, TorrentHandle};
use crate::torrent::sessions::Sessions;
use chrono::Utc;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use streamarr_downloader_common::queue::{Slot, SlotState};
use streamarr_downloader_common::service::Downloader;
use streamarr_downloader_common::webhooks::{WebhookClient, WebhookEvent};
use tracing::{error, info, warn};
use uuid::Uuid;

pub struct DownloadWorker {
    config: Config,
    service: Arc<Downloader<Sessions>>,
    db: Arc<Database>,
    webhook_client: Arc<WebhookClient>,
}

impl DownloadWorker {
    pub fn new(
        config: Config,
        service: Arc<Downloader<Sessions>>,
        db: Arc<Database>,
        webhook_client: Arc<WebhookClient>,
    ) -> Self {
        Self {
            config,
            service,
            db,
            webhook_client,
        }
    }

    pub async fn run(self: Arc<Self>) {
        let mut active = tokio::task::JoinSet::new();
        loop {
            self.service.control.wait_if_paused().await;
            let access = self.service.network.acquire().await;
            let pending = !self.service.queue.is_empty();
            if pending && access.ready() && !self.service.control.is_paused() {
                let (runtime, engine) = match access
                    .resources
                    .get(&self.config, &access, &self.service.control)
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
                if let Some(slot) = self.service.queue.next(
                    self.config.download.max_concurrent_jobs,
                    !self.service.control.is_paused(),
                ) {
                    let worker = self.clone();
                    let task = runtime.spawn(async move {
                        let _network_lease = access;
                        if let Err(error) = worker.process_job(&slot, &engine).await {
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
                self.service
                    .queue
                    .next(self.config.download.max_concurrent_jobs, false);
            }
            drop(access);
            tokio::select! {
                _ = tokio::time::sleep(std::time::Duration::from_secs(1)), if pending => {}
                _ = self.service.queue.changed() => {}
                done = active.join_next(), if !active.is_empty() => {
                    if let Some(Err(error)) = done {
                        error!("Torrent task failed: {error}");
                    }
                }
            }
        }
    }

    async fn process_job(&self, slot: &Slot, engine: &TorrentEngine) -> rusqlite::Result<()> {
        let job_id = slot.job_id;
        let Some(mut job) = self.db.claim(slot)? else {
            return Ok(());
        };
        info!("Starting torrent download for job {job_id}");
        let output = match Output::prepare(&self.config.download.directory, &job).await {
            Ok(output) => output,
            Err(error) => {
                self.fail_job(job_id, &format!("Invalid destination: {error}"))
                    .await?;
                return Ok(());
            }
        };
        if !output.resume {
            job.destination = Some(output.path.to_string_lossy().into_owned());
            job.started_at = Some(Utc::now());
            let saved = self.db.update_job(&job);
            if !matches!(saved, Ok(true)) {
                // A pause could have arrived while creating the empty directory.
                let _ = tokio::fs::remove_dir(&output.path).await;
                return saved.map(|_| ());
            }
        }
        let Some(source) = self.db.source(job_id)? else {
            return self.fail_job(job_id, "No torrent source found").await;
        };
        // A magnet waiting for its first peer has no handle yet. Only restart
        // the lookup when the scheduler and the global controls both allow it.
        let handle = loop {
            if self.service.wait_while(slot, SlotState::Preempted).await == SlotState::Revoked {
                return Ok(());
            }
            tokio::select! {
                biased;
                result = engine.attach(&source, &output) => match result {
                    Ok(handle) => break handle,
                    Err(error) => return self.fail_job(job_id, &error.to_string()).await,
                },
                _ = self.service.wait_while(slot, SlotState::Running) => {}
            }
        };
        drop(source);

        let completed = self.monitor_torrent(slot, &mut job, &handle, engine).await;
        // Release all handles before returning the slot or touching archives.
        // delete_files=false leaves even a partially downloaded file intact.
        if let Err(error) = engine.detach(&handle).await {
            warn!("Could not release torrent for job {job_id}: {error}");
        }
        if completed? {
            self.finish_job(&job, &output.path).await;
        }
        Ok(())
    }

    async fn monitor_torrent(
        &self,
        slot: &Slot,
        job: &mut Job,
        handle: &TorrentHandle,
        engine: &TorrentEngine,
    ) -> rusqlite::Result<bool> {
        let job_id = job.id;
        let mut parked = false;
        let mut state = SlotState::Running;
        loop {
            if state == SlotState::Revoked {
                return Ok(false);
            }
            let preempted = state == SlotState::Preempted;
            if preempted != parked {
                // Torrent metadata can still be initializing. Retry the
                // transition on the next poll without discarding pieces.
                match engine.set_preempted(handle, preempted).await {
                    Ok(()) => parked = preempted,
                    Err(e) => warn!("Could not change priority for {job_id}: {e}"),
                }
            }
            // Sample live progress once a second. A parked handle can sleep
            // until the scheduler changes its mind or the job is stopped.
            tokio::select! {
                biased;
                next = self.service.wait_while(slot, state) => {
                    state = next;
                    continue;
                }
                _ = tokio::time::sleep(std::time::Duration::from_secs(1)), if !parked || !preempted => {}
            }
            if parked || preempted {
                continue;
            }
            let status = match engine.get_status(handle) {
                Ok(s) => s,
                Err(e) => {
                    self.fail_job(job_id, &format!("Engine status error: {}", e))
                        .await?;
                    return Ok(false);
                }
            };

            if let Some(ref err) = status.error {
                self.fail_job(job_id, err).await?;
                return Ok(false);
            }

            // Initializing reports verification progress, not the amount
            // downloaded. Keep the last measured transfer until checks finish.
            if status.checking {
                continue;
            }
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
                    self.service.queue.seeding(job_id);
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

            if !self.db.update_job(job)? {
                return Ok(false);
            }
            if job.status == JobStatus::Completed {
                return Ok(true);
            }
        }
    }

    async fn finish_job(&self, job: &Job, dir: &Path) {
        let job_id = job.id;
        let mut files = Vec::new();
        if let Err(e) = Self::extract_archives(dir).await {
            warn!("Job {} archive extraction failed: {}", job_id, e);
        }
        if let Ok(mut rd) = tokio::fs::read_dir(dir).await {
            while let Ok(Some(entry)) = rd.next_entry().await {
                if entry.file_type().await.is_ok_and(|ft| ft.is_file()) {
                    files.push(entry.file_name().to_string_lossy().into_owned());
                }
            }
        }
        info!("Job {} completed successfully", job_id);
        self.webhook_client
            .send_terminal(
                WebhookEvent::JobCompleted,
                job_id,
                &job.name,
                &job.category,
                &job.destination,
                Some(dir.to_string_lossy().into_owned()),
                files,
                None,
            )
            .await;
    }

    async fn fail_job(&self, job_id: Uuid, error_msg: &str) -> rusqlite::Result<()> {
        let Some(mut job) = self.db.get_job(job_id)? else {
            return Ok(());
        };
        job.status = JobStatus::Failed;
        job.error = Some(error_msg.to_string());
        job.completed_at = Some(Utc::now());
        if !self.db.update_job(&job)? {
            return Ok(());
        }
        error!("Job {job_id} failed: {error_msg}");
        self.webhook_client
            .send_terminal(
                WebhookEvent::JobFailed,
                job_id,
                &job.name,
                &job.category,
                &job.destination,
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
