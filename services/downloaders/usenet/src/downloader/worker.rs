use super::{resume::Prefix, storage};
use crate::config::Config;
use crate::db::Database;
use crate::downloader::cache::ArticleCache;
use crate::downloader::control::DownloadControl;
use crate::downloader::decoder::{decode_yenc, is_dmca_content};
use crate::downloader::nntp_client::NntpPool;
use crate::downloader::nzb_parser::parse_nzb;
use crate::downloader::par2file::{
    classify_par2_output, recovery_blocks_in_volume, Par2Outcome,
};
use crate::error::AppError;
use crate::models::job::{Job, JobStatus};
use crate::queue::priority_queue::PriorityQueue;
use crate::webhooks::client::{WebhookClient, WebhookEvent, WebhookPayload};
use chrono::{DateTime, Utc};
use rand::Rng;
use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tokio::io::AsyncWriteExt;
use tokio::sync::RwLock;
use tracing::{error, info, warn};
use uuid::Uuid;

// Internal, never sent as a failed-release webhook. The worker keeps the
// flushed prefix and retries the same immutable job after provider recovery.
const PROVIDER_UNAVAILABLE: &str = "NNTP provider temporarily unavailable";

#[derive(Debug, thiserror::Error)]
enum SegmentFailure {
    #[error("{0}")]
    Missing(String),
    #[error("{0}")]
    Corrupt(String),
    #[error("NNTP provider temporarily unavailable")]
    Unavailable,
}

impl SegmentFailure {
    fn account(self, missing: &AtomicUsize, failed: &AtomicUsize) -> Result<(), String> {
        match self {
            Self::Unavailable => return Err(PROVIDER_UNAVAILABLE.into()),
            Self::Missing(_) => { missing.fetch_add(1, Ordering::Relaxed); }
            Self::Corrupt(_) => {}
        }
        failed.fetch_add(1, Ordering::Relaxed);
        warn!("Unrecoverable segment: {self}");
        Ok(())
    }
}

/// Resolve a caller-supplied destination path against the configured download
/// root. Rejects absolute paths, traversal segments, and anything that resolves
/// outside the root. The API has no auth right now, so callers can ask for any
/// path; this keeps writes inside the bind-mounted volume.
fn sanitize_destination(root: &Path, requested: Option<&str>, fallback_name: &str) -> Result<PathBuf, String> {
    let root_canonical = root
        .canonicalize()
        .unwrap_or_else(|_| root.to_path_buf());

    let candidate = match requested {
        Some(s) if !s.is_empty() => {
            let p = Path::new(s);
            if p.is_absolute() {
                let abs_canonical = p
                    .canonicalize()
                    .unwrap_or_else(|_| p.to_path_buf());
                if !abs_canonical.starts_with(&root_canonical) {
                    return Err(format!(
                        "destination {:?} escapes download root {:?}",
                        p, root_canonical
                    ));
                }
                abs_canonical
            } else {
                for component in p.components() {
                    if matches!(component, Component::ParentDir | Component::RootDir | Component::Prefix(_)) {
                        return Err(format!("destination {:?} contains traversal components", p));
                    }
                }
                root_canonical.join(p)
            }
        }
        _ => root_canonical.join(fallback_name),
    };

    Ok(candidate)
}

pub type JobStore = Arc<RwLock<HashMap<Uuid, Job>>>;

#[derive(Clone)]
pub struct DownloadWorker {
    config: Config,
    queue: Arc<PriorityQueue>,
    jobs: JobStore,
    db: Arc<Database>,
    nntp_pool: Arc<NntpPool>,
    webhook_client: Arc<WebhookClient>,
    article_cache: ArticleCache,
    control: Arc<DownloadControl>,
    space: storage::Space,
}

async fn loop_restore(
    db: &Database,
    job: Uuid,
    path: &Path,
    count: usize,
) -> Result<Prefix, String> {
    for attempt in 0.. {
        match Prefix::restore(db, job, path, count).await {
            Ok(p) => return Ok(p),
            Err(e) => {
                if !storage::backoff(&e, attempt).await {
                    return Err(DownloadWorker::disk_err("Resume", path, &e));
                }
            }
        }
    }
    unreachable!()
}

impl DownloadWorker {
    pub fn new(
        config: Config,
        queue: Arc<PriorityQueue>,
        jobs: JobStore,
        db: Arc<Database>,
        webhook_client: Arc<WebhookClient>,
        control: Arc<DownloadControl>,
    ) -> Self {
        let nntp_pool = Self::pool(&config, &control);
        let article_cache = ArticleCache::new(config.download.article_cache_mb * 1024 * 1024);
        Self {
            config,
            queue,
            jobs,
            db,
            nntp_pool,
            webhook_client,
            article_cache,
            space: storage::Space::default(),
            control,
        }
    }

    fn pool(config: &Config, control: &Arc<DownloadControl>) -> Arc<NntpPool> {
        let timeout = Duration::from_secs(config.nntp.timeout_secs);
        Arc::new(
            NntpPool::with_backups(
                config.usenet.clone(),
                config.backup_servers.clone(),
                timeout,
            )
            .with_control(control)
            .with_pipeline_depth(config.nntp.pipeline_requests),
        )
    }

    pub async fn run(mut self) {
        let mut active = tokio::task::JoinSet::new();
        let defaults = self.config.clone();
        if !self.control.is_paused() {
            if let Some((provider, settings)) = defaults.usenet.provider() {
                self.apply_settings(&defaults, provider, settings);
                self.nntp_pool.prewarm().await;
            }
        }
        let mut keepalive = tokio::time::interval(Duration::from_secs(60));
        keepalive.tick().await;
        loop {
            self.control.wait_if_paused().await;
            let ready = if let Some((provider, settings)) = defaults.usenet.provider() {
                self.apply_settings(&defaults, provider, settings);
                self.nntp_pool.available()
            } else {
                false
            };
            if let Some(slot) = self.queue.next(
                self.config.download.max_concurrent_jobs,
                ready && !self.control.is_paused(),
            ) {
                let worker = self.clone();
                active.spawn(async move {
                    worker.process_job(slot.job_id).await;
                    drop(slot);
                });
                continue;
            }

            // Even a full queue wakes immediately for a playback request.
            tokio::select! {
                done = active.join_next(), if !active.is_empty() => {
                    if let Some(Err(e)) = done {
                        error!("Download task failed: {e}");
                    }
                }
                _ = self.queue.changed() => {}
                _ = keepalive.tick() => {
                    let pool = self.nntp_pool.clone();
                    tokio::spawn(async move { pool.keepalive_all().await });
                }
                _ = tokio::time::sleep(Duration::from_secs(2)), if !self.queue.is_empty() => {}
            }
        }
    }

    fn apply_settings(
        &mut self,
        defaults: &Config,
        provider: crate::config::UsenetConfig,
        settings: crate::config::JobSettings,
    ) {
        let old_depth = self.config.nntp.pipeline_requests;
        settings.apply(&mut self.config, defaults);
        if self.config.usenet != provider || self.config.nntp.pipeline_requests != old_depth {
            self.config.usenet = provider;
            // Each in-flight job holds its previous pool until it finishes.
            self.nntp_pool = Self::pool(&self.config, &self.control);
        }
    }

    /// Connection failures are not evidence about the contents of an NZB.
    /// Keep the same ID, data and prefix records. Never emit a failure webhook
    /// or let a concurrent cancel/manual pause be undone by this retry.
    async fn defer_job(&self, id: Uuid) {
        let mut jobs = self.jobs.write().await;
        let Some(job) = jobs.get_mut(&id) else { return };
        let status = match job.status {
            JobStatus::Downloading => JobStatus::Queued,
            JobStatus::Paused => JobStatus::Paused,
            _ => return,
        };
        if let Err(e) = self.db.update_job_status(&id, &status, Some(PROVIDER_UNAVAILABLE), None, None) {
            error!("Cannot preserve deferred job {id}: {e}");
            self.control.set_paused(true);
        }
        job.status = status;
        job.started_at = None;
        job.speed_bps = 0;
        job.error = Some(PROVIDER_UNAVAILABLE.into());
        if job.status == JobStatus::Queued {
            warn!("Keeping job {id} queued until NNTP recovers");
            self.queue.push(crate::models::job::QueueEntry {
                job_id: id,
                priority: job.priority,
                created_at: job.created_at,
            });
        }
    }

    async fn process_job(&self, job_id: Uuid) {
        info!("Starting download for job {}", job_id);

        if self.config.download.propagation_delay_secs > 0 {
            info!("Job {} waiting {}s for propagation", job_id, self.config.download.propagation_delay_secs);
            tokio::time::sleep(Duration::from_secs(self.config.download.propagation_delay_secs)).await;
        }

        let (nzb_content, raw_destination, webhook_url, job_name) = {
            let mut jobs = self.jobs.write().await;
            let job = match jobs.get_mut(&job_id) {
                Some(j) => j,
                None => {
                    warn!("Job {} not found in memory, attempting webhook from DB record", job_id);
                    drop(jobs);
                    if let Some(db_job) = self.db.get_job(&job_id).ok().flatten() {
                        let url = db_job.webhook_url.clone()
                            .unwrap_or_else(|| self.webhook_client.default_url().to_string());
                        self.fail_job_infra(job_id, "Job dropped from in-memory queue", &url).await;
                    }
                    return;
                }
            };
            if job.status != JobStatus::Queued {
                return;
            }
            let started = Utc::now();
            if let Err(e) = self.db.update_job_status(
                &job_id,
                &JobStatus::Downloading,
                None,
                Some(started),
                None,
            ) {
                error!("Cannot start job {job_id}: {e}");
                self.control.set_paused(true);
                self.queue.push(crate::models::job::QueueEntry {
                    job_id,
                    priority: job.priority,
                    created_at: job.created_at,
                });
                return;
            }
            job.status = JobStatus::Downloading;
            job.error = None;
            job.started_at = Some(started);
            job.speed_bps = 0;
            let webhook = job.webhook_url.clone()
                .unwrap_or_else(|| self.webhook_client.default_url().to_string());
            (job.nzb_content.clone(), job.destination.clone(), webhook, job.name.clone())
        };

        let dest_dir = match sanitize_destination(
            &self.config.download.directory,
            raw_destination.as_deref(),
            &job_name,
        ) {
            Ok(p) => p.to_string_lossy().into_owned(),
            Err(e) => {
                self.fail_job_infra(job_id, &format!("Invalid destination: {}", e), &webhook_url).await;
                return;
            }
        };

        let nzb = match parse_nzb(&nzb_content) {
            Ok(nzb) => nzb,
            Err(e) => { self.fail_job(job_id, &format!("NZB parse error: {}", e), &webhook_url).await; return; }
        };

        let publish_date: Option<DateTime<Utc>> = nzb.publish_date;
        if !self.nntp_pool.within_retention(publish_date) {
            self.fail_job(job_id, "Outside retention on all configured providers", &webhook_url).await;
            return;
        }

        // --- Pre-check: STAT a sample of segments to detect dead/DMCA'd releases ---
        // Collect all message IDs and groups from the first data file for sampling.
        let (precheck_ids, precheck_groups) = {
            let data_files: Vec<_> = nzb.files.iter().filter(|f| !f.is_par2()).collect();
            let ids: Vec<String> = data_files.iter()
                .flat_map(|f| f.segments.iter().map(|s| s.message_id.clone()))
                .collect();
            let groups: Vec<String> = data_files.first()
                .map(|f| f.groups.clone())
                .unwrap_or_default();
            (ids, groups)
        };

        if Self::wait_for_job(&self.control, &self.jobs, job_id, Some(&self.queue)).await {
            return;
        }
        if !precheck_ids.is_empty() && !self.db.has_prefix(job_id).unwrap_or(false) {
            match self.nntp_pool.pre_check(&precheck_ids, &precheck_groups).await {
                Ok((missing, sampled)) if sampled > 0 => {
                    let pct = (missing as f64 / sampled as f64) * 100.0;
                    if pct > 50.0 && self.nntp_pool.server_count() == 1 {
                        self.fail_job(
                            job_id,
                            &format!("Pre-check failed: {}/{} sampled articles missing ({:.0}%) — release is likely dead or DMCA'd", missing, sampled, pct),
                            &webhook_url,
                        ).await;
                        return;
                    }
                    if missing > 0 {
                        warn!("Job {}: pre-check found {}/{} missing articles ({:.0}%) — continuing with download", job_id, missing, sampled, pct);
                    } else {
                        info!("Job {}: pre-check passed ({} articles verified on server)", job_id, sampled);
                    }
                }
                Ok(_) => {}
                Err(_) if !self.nntp_pool.available() => {
                    self.defer_job(job_id).await;
                    return;
                }
                Err(_) => warn!("Job {job_id}: STAT inconclusive, checking article bodies"),
            }
        }

        let total_bytes = nzb.total_bytes();
        let mut names = std::collections::HashSet::new();
        if nzb.files.iter().any(|f| {
            f.filename.is_empty()
                || f.filename == "."
                || f.filename == ".."
                || !names.insert(&f.filename)
        }) {
            self.fail_job(job_id, "Ambiguous NZB filenames", &webhook_url)
                .await;
            return;
        }
        { let mut jobs = self.jobs.write().await; if let Some(job) = jobs.get_mut(&job_id) { job.total_bytes = total_bytes; } }

        let dest_path = PathBuf::from(&dest_dir);
        let temp_path = self.config.download.temp_directory.join(job_id.to_string());

        let mut space = self.space.job(job_id);
        let archive = nzb.files.iter().any(|f| {
            let name = f.filename.to_lowercase();
            [".rar", ".zip", ".7z", ".001"]
                .iter()
                .any(|suffix| name.ends_with(suffix))
        });
        let output = if archive { total_bytes } else { 0 };
        for path in [&dest_path, &temp_path] {
            for attempt in 0.. {
                match tokio::fs::create_dir_all(path).await {
                    Ok(()) => break,
                    Err(e) => {
                        if storage::backoff(&e, attempt).await {
                            continue;
                        }
                        self.pause_storage(job_id, &e.to_string()).await;
                        return;
                    }
                }
            }
        }
        if let Err(e) = space
            .check(&temp_path, &dest_path, total_bytes, output)
            .await
        {
            self.pause_storage(job_id, &e.to_string()).await;
            return;
        }

        let downloaded_bytes = Arc::new(AtomicU64::new(0));

        // Progress reporter
        let progress_jobs = self.jobs.clone();
        let progress_db = self.db.clone();
        let network_bytes = Arc::new(AtomicU64::new(0));
        let progress_network = network_bytes.clone();
        let progress_control = self.control.clone();
        let progress_queue = self.queue.clone();
        let progress_counter = downloaded_bytes.clone();
        let progress_total = total_bytes;
        let progress_handle = tokio::spawn(async move {
            let mut db_tick = 0u32;
            let mut last_bytes = 0u64;
            // EWMA-smoothed speed so the UI number doesn't jitter every tick
            // (SABnzbd bpsmeter); resets to 0 while parked since bytes stall.
            let mut speed_ewma = 0.0f64;
            const TICK: f64 = 0.5;
            loop {
                tokio::time::sleep(Duration::from_millis(500)).await;
                let bytes = progress_counter.load(Ordering::Relaxed);
                let progress = if progress_total > 0 { (bytes as f64 / progress_total as f64) * 100.0 } else { 0.0 };
                let received = progress_network.load(Ordering::Relaxed);
                let instant = ((received.saturating_sub(last_bytes)) as f64 / TICK).max(0.0);
                speed_ewma = 0.4 * instant + 0.6 * speed_ewma;
                last_bytes = received;

                let mut jobs = progress_jobs.write().await;
                if let Some(job) = jobs.get_mut(&job_id) {
                    if matches!(
                        job.status,
                        JobStatus::Completed | JobStatus::Failed | JobStatus::Cancelled
                    ) {
                        break;
                    }
                    if progress_control.is_paused() || job.status == JobStatus::Paused || progress_queue.is_preempted(job_id) {
                        speed_ewma = 0.0;
                    }
                    job.downloaded_bytes = bytes;
                    job.progress = progress;
                    job.speed_bps = speed_ewma as u64;
                } else { break; }
                drop(jobs);
                db_tick += 1;
                if db_tick % 10 == 0 {
                    if let Err(e) = progress_db.update_job_progress(
                        &job_id,
                        progress,
                        bytes,
                        progress_total,
                        speed_ewma as u64,
                    ) {
                        error!("Failed to persist progress: {e}");
                        progress_control.set_paused(true);
                    }
                }
            }
        });

        let (essential_files, par2_volumes) = nzb.split_par2_volumes();
        let has_par2_files = nzb.has_par2();
        let nzb_password = nzb.password.clone();

        if !par2_volumes.is_empty() {
            info!("Job {}: {} essential files + {} PAR2 volumes (on-demand)", job_id, essential_files.len(), par2_volumes.len());
        }

        // Recovery blocks the on-demand PAR2 volumes could contribute in the
        // best case. A post whose missing segments exceed this can never be
        // repaired, so the download aborts instead of letting every connection
        // retry dead articles — dead/DMCA'd uploads used to occupy a job slot
        // for many minutes and starve the healthy jobs of connections.
        let par2_capacity: Option<usize> = if par2_volumes.is_empty() {
            None
        } else {
            let mut sum = 0usize;
            let mut complete = true;
            for vol in &par2_volumes {
                match recovery_blocks_in_volume(&vol.filename) {
                    Some(blocks) => sum += blocks as usize,
                    None => {
                        complete = false;
                        break;
                    }
                }
            }
            complete.then_some(sum)
        };

        let total_failed = Arc::new(AtomicUsize::new(0));
        let perm_missing = Arc::new(AtomicUsize::new(0));

        // Count total RAR volumes for direct unpack tracking
        let total_rar_volumes: usize = essential_files.iter()
            .filter(|f| f.filename.to_lowercase().ends_with(".rar"))
            .count();
        let completed_rar_volumes = Arc::new(AtomicUsize::new(0));

        // Channel to notify when a RAR volume file is written
        let (rar_done_tx, mut rar_done_rx) = tokio::sync::mpsc::channel::<PathBuf>(total_rar_volumes.max(1));

        // Spawn Direct Unpack task — starts extracting as soon as part01 arrives.
        // unrar reads volumes sequentially and will block waiting for later parts
        // to appear on disk as they are downloaded.
        let unpack_temp = temp_path.clone();
        let unpack_password = nzb_password.clone();
        let unpack_handle = if self.config.download.direct_unpack && total_rar_volumes > 0 {
            Some(tokio::spawn(async move {
                // Wait until part01 (or the only .rar) arrives, then launch unrar.
                // unrar will block internally waiting for subsequent volumes.
                let mut first_rar: Option<PathBuf> = None;

                while let Some(path) = rar_done_rx.recv().await {
                    let name = path.file_name().unwrap_or_default().to_string_lossy().to_lowercase();
                    // Accept a plain .rar or a .part01/.part001 volume as the trigger
                    let is_first_volume = !name.contains(".part")
                        || name.contains(".part01.rar")
                        || name.contains(".part001.rar");
                    if is_first_volume && first_rar.is_none() {
                        first_rar = Some(path.clone());
                        // Start unrar now — it will block waiting for subsequent volumes
                        break;
                    }
                }

                // If we didn't receive the first volume via channel, scan the directory
                let rar_file = if let Some(f) = first_rar {
                    f
                } else {
                    match Self::find_first_rar(&unpack_temp).await {
                        Some(f) => f,
                        None => return Err("No RAR files found for extraction".to_string()),
                    }
                };

                info!("Direct Unpack: starting unrar on {} (remaining volumes download in parallel)", rar_file.display());

                let mut cmd = tokio::process::Command::new("unrar");
                cmd.kill_on_drop(true);
                cmd.args(["x", "-y", "-o+"]);
                if let Some(ref pw) = unpack_password {
                    cmd.arg(format!("-p{}", pw));
                } else {
                    cmd.arg("-p-");
                }
                cmd.arg(&rar_file);
                cmd.arg(format!("{}/", unpack_temp.display()));

                // Use a long timeout — unrar may block waiting for volumes to appear
                let output = tokio::time::timeout(
                    Duration::from_secs(3600),
                    cmd.output(),
                )
                .await
                .map_err(|_| "unrar timed out after 1 hour".to_string())?
                .map_err(|e| format!("Failed to execute unrar: {}", e))?;

                if !output.status.success() {
                    let stderr = String::from_utf8_lossy(&output.stderr);
                    let stdout = String::from_utf8_lossy(&output.stdout);
                    return Err(format!("RAR extraction failed: {} {}", stdout.trim(), stderr.trim()));
                }

                info!("Direct Unpack: extraction complete");

                // Clean up archive files
                Self::cleanup_archives(&unpack_temp).await;

                Ok(())
            }))
        } else {
            // No Direct Unpack — close the receiver so senders don't buffer forever.
            // The fallback `extract_archives` path runs after PAR2 repair completes.
            drop(rar_done_rx);
            None
        };

        // Files download in parallel. Peak RAM is now bounded by the global
        // ArticleCache budget (see downloader/cache.rs), so the old hard cap of
        // 10 concurrent files is no longer needed to prevent OOM — connection
        // count (NNTP pool) and the cache budget are the real limiters. Keep a
        // generous ceiling just to bound task/FD count on huge NZBs.
        let file_semaphore = Arc::new(tokio::sync::Semaphore::new(64));
        let mut file_handles = tokio::task::JoinSet::new();

        for file in &essential_files {
            let pool = self.nntp_pool.clone();
            let counter = network_bytes.clone();
            let written = downloaded_bytes.clone();
            let db = self.db.clone();
            let failed_counter = total_failed.clone();
            let missing_counter = perm_missing.clone();
            let file_path = temp_path.join(&file.filename);
            let segments = file.segments.clone();
            let groups = file.groups.clone();
            let jobs = self.jobs.clone();
            let jid = job_id;
            let is_rar = file.filename.to_lowercase().ends_with(".rar");
            let rar_tx = if is_rar { Some(rar_done_tx.clone()) } else { None };
            let rar_completed = completed_rar_volumes.clone();
            let pipeline_depth = self.config.nntp.pipeline_requests;
            let file_permit = file_semaphore.clone();
            let cache = self.article_cache.clone();
            let control = self.control.clone();
            let queue = self.queue.clone();

            file_handles.spawn(async move {
                let _permit = file_permit.acquire().await
                    .map_err(|e| format!("File semaphore error: {}", e))?;
                {
                    let jobs = jobs.read().await;
                    if let Some(job) = jobs.get(&jid) {
                        if job.status == JobStatus::Cancelled { return Err("Cancelled".to_string()); }
                    }
                }

                if let Some(parent) = file_path.parent() {
                    let _ = tokio::fs::create_dir_all(parent).await;
                }

                // Streaming assembler: segments arrive sorted ascending
                // (nzb_parser sorts them) and each batch is written straight
                // to the file in order, then dropped — a file never holds more
                // than one batch in RAM (vs. the old whole-file BTreeMap that
                // used ~7 GB on big releases). Byte output is identical: failed
                // segments are skipped, the rest concatenated in order.
                let mut prefix = loop_restore(&db,jid,&file_path,segments.len()).await?;
                written.fetch_add(prefix.bytes,Ordering::Relaxed);
                let skip=prefix.segments;
                let mut file_failed = 0usize;

                // Effective batch: pipeline depth when pipelining, otherwise a
                // fixed window so the sequential path is memory-bounded too
                // instead of fetching every segment of the file at once.
                let batch_size = if pipeline_depth > 1 { pipeline_depth } else { 30 };

                for chunk in segments[skip..].chunks(batch_size) {
                    // Pause/cancel checkpoint at each batch boundary. Parks
                    // here (no pool connections held between batches) while
                    // the job or whole downloader is paused.
                    let chunk_bytes: usize = chunk.iter().map(|s| s.bytes as usize).sum();
                    let _reservation = loop {
                        if Self::wait_for_job(&control, &jobs, jid, Some(&queue)).await {
                            return Err("Cancelled".to_string());
                        }
                        let reservation = cache.reserve(chunk_bytes).await;
                        // A request can arrive while awaiting the cache. Never
                        // park a background task holding the next batch's RAM.
                        let state = jobs.read().await;
                        if state.get(&jid).is_some_and(|job|
                            job.status == JobStatus::Downloading && !queue.is_preempted(jid)
                        ) && !control.is_paused() {
                            break reservation;
                        }
                    };
                    if pipeline_depth > 1 && segments.len() > 1 {
                        let mids: Vec<String> = chunk.iter().map(|s| s.message_id.clone()).collect();
                        let results = pool.fetch_pipelined_batch(&mids, &groups, publish_date).await;
                        for (seg, (_, result)) in chunk.iter().zip(results.into_iter()) {
                            let decoded = match result {
                                Ok(body) if is_dmca_content(&body) => {
                                    Err(SegmentFailure::Missing(format!("Takedown for segment {}", seg.number)))
                                }
                                Ok(body) => match decode_yenc(&body) {
                                    Ok(d) if d.crc_valid => {
                                        counter.fetch_add(d.data.len() as u64, Ordering::Relaxed);
                                        Ok(d.data)
                                    }
                                    _ => Self::fetch_segment(pool.clone(), seg.message_id.clone(), seg.number, counter.clone(), groups.clone(), publish_date).await.map(|(_, d)| d),
                                },
                                Err(_) if !pool.available() => Err(SegmentFailure::Unavailable),
                                Err(_) => Self::fetch_segment(pool.clone(), seg.message_id.clone(), seg.number, counter.clone(), groups.clone(), publish_date).await.map(|(_, d)| d),
                            };
                            let data = match decoded {
                                Ok(data) => Some(data),
                                Err(failure) => {
                                    failure.account(&missing_counter, &failed_counter)?;
                                    file_failed += 1;
                                    None
                                }
                            };
                            if let Some(data) = data {
                                Self::write_segment(&mut prefix,&file_path,&data,&control,&jobs,jid).await?;
                                written.fetch_add(data.len() as u64,Ordering::Relaxed);
                            }
                        }
                    } else {
                        // Sequential window: fetch the batch concurrently, then
                        // write results in segment order (push order == sorted).
                        let mut seg_handles = Vec::with_capacity(chunk.len());
                        for segment in chunk {
                            let p = pool.clone();
                            let mid = segment.message_id.clone();
                            let sn = segment.number;
                            let ctr = counter.clone();
                            let grps = groups.clone();
                            seg_handles.push(tokio::spawn(async move {
                                Self::fetch_segment(p, mid, sn, ctr, grps, publish_date).await
                            }));
                        }
                        for handle in seg_handles {
                            let data = match handle.await {
                                Ok(Ok((_num, d))) => Some(d),
                                Ok(Err(e)) => {
                                    e.account(&missing_counter, &failed_counter)?;
                                    file_failed += 1;
                                    None
                                }
                                Err(_) => return Err(PROVIDER_UNAVAILABLE.into()),
                            };
                            if let Some(data) = data {
                                Self::write_segment(&mut prefix,&file_path,&data,&control,&jobs,jid).await?;
                                written.fetch_add(data.len() as u64,Ordering::Relaxed);
                            }
                        }
                    }
                    if file_failed==0 {
                        for attempt in 0.. {
                            match prefix.commit(&db,jid,&file_path).await {
                                Ok(())=>break,
                                Err(e)=>if !storage::backoff(&e,attempt).await {return Err(Self::disk_err("Checkpoint",&file_path,&e))},
                            }
                        }
                    }
                    // _reservation drops here → the next batch can only start
                    // fetching once this one has been written to disk.

                    // Fail fast on unrecoverable posts: more missing segments
                    // than PAR2 could ever repair means the upload is dead (or
                    // DMCA-removed), so stop instead of burning bandwidth on
                    // the remaining segments.
                    let failed_total = failed_counter.load(Ordering::Relaxed);
                    let unrecoverable = match par2_capacity {
                        Some(capacity) => failed_total > capacity,
                        // No usable PAR2 capacity: only a large file whose
                        // failure rate is clearly fatal triggers the abort.
                        None => segments.len() >= 100 && file_failed * 4 > segments.len(),
                    };
                    if unrecoverable {
                        // `failed_total` counts the whole release, `file_failed`
                        // only this file — quoting them as "X of Y" mixed two
                        // different counters ("113 of 62 segments missing").
                        return Err(format!(
                            "ABORT: {} segment(s) missing in the release ({} in {:?}), PAR2 can repair {} — release is dead or taken down",
                            failed_total,
                            file_failed,
                            file_path.file_name().unwrap_or_default(),
                            par2_capacity
                                .map(|c| c.to_string())
                                .unwrap_or_else(|| "none".to_string()),
                        ));
                    }
                }

                if file_failed > 0 {
                    warn!("File {:?} had {}/{} failed segments",
                        file_path.file_name().unwrap_or_default(), file_failed, segments.len());
                }

                if prefix.bytes==0 {return Ok(());}
                drop(prefix);

                info!("Written file: {}", file_path.display());

                // Notify Direct Unpack that this RAR volume is ready
                if is_rar {
                    rar_completed.fetch_add(1, Ordering::Relaxed);
                    if let Some(tx) = rar_tx {
                        let _ = tx.send(file_path).await;
                    }
                }

                Ok(())
            });
        }

        // Drop our sender so the unpack task's recv() will end when all senders drop
        drop(rar_done_tx);

        // Wait for all file downloads to complete
        while let Some(outcome) = file_handles.join_next().await {
            if !matches!(outcome, Ok(Ok(()))) {
                file_handles.shutdown().await;
                if let Some(task) = unpack_handle.as_ref() {
                    task.abort();
                }
            }
            match outcome {
                Ok(Ok(())) => {}
                Ok(Err(e)) => {
                    if e == "Cancelled" { progress_handle.abort(); return; }
                    progress_handle.abort();
                    if e == PROVIDER_UNAVAILABLE {
                        self.defer_job(job_id).await;
                        return;
                    }
                    if e.starts_with("DISKFULL:") || e.starts_with("STORAGE:") {
                        self.pause_storage(job_id, &e).await;
                        return;
                    }
                    self.fail_job(job_id, &e, &webhook_url).await;
                    return;
                }
                Err(e) => {
                    progress_handle.abort();
                    self.fail_job_infra(job_id, &format!("File task panicked: {}", e), &webhook_url).await;
                    return;
                }
            }
        }

        let total_failed_segments = total_failed.load(Ordering::Relaxed);
        let permanently_missing = perm_missing.load(Ordering::Relaxed);
        progress_handle.abort();

        // --- PAR2: only verify/repair if there were failed segments ---
        // When all CRC32 checks passed, skip PAR2 (like SABnzbd's quick-check)
        if total_failed_segments > 0 && has_par2_files {
            info!("Job {} had {} failed segments ({} missing), running PAR2",
                job_id, total_failed_segments, permanently_missing);
            if let Err(e) = self
                .par2_repair_with_volumes(&temp_path, &par2_volumes, publish_date)
                .await
            {
                if e == PROVIDER_UNAVAILABLE {
                    self.defer_job(job_id).await;
                    return;
                }
                // "post incomplete…" already says what is wrong; wrapping it in
                // "PAR2 repair failed" made a dead upload look like a repair bug.
                let msg = if e.starts_with("post incomplete") {
                    e
                } else {
                    format!("PAR2 repair failed: {}", e)
                };
                self.fail_job(job_id, &msg, &webhook_url).await;
                return;
            }
            info!("Job {} PAR2 stage complete", job_id);
        } else if total_failed_segments > 0 && !has_par2_files {
            let total_segments = nzb.total_segments();
            self.fail_job(job_id, &format!("{total_failed_segments}/{total_segments} segments failed without recovery data"),&webhook_url).await;
            return;
        } else if total_failed_segments == 0 {
            info!("Job {} all CRC32 checks passed — skipping PAR2 verify", job_id);
        }

        if Self::wait_for_job(&self.control, &self.jobs, job_id, Some(&self.queue)).await {
            if let Some(task) = unpack_handle.as_ref() {
                task.abort();
            }
            return;
        }
        if let Err(e) = space.check(&temp_path, &dest_path, 0, output).await {
            self.pause_storage(job_id, &e.to_string()).await;
            return;
        }
        // --- Wait for Direct Unpack to finish (if running) ---
        if let Some(handle) = unpack_handle {
            match handle.await {
                Ok(Ok(())) => {
                    info!("Job {} Direct Unpack completed", job_id);
                }
                Ok(Err(e)) => {
                    // Direct Unpack failed — try normal extraction as fallback
                    warn!("Job {} Direct Unpack failed ({}), trying normal extraction", job_id, e);
                    if let Err(e2) = Self::extract_archives(&temp_path, nzb_password.as_deref()).await {
                        self.fail_job(job_id, &format!("RAR extraction failed: {}", e2), &webhook_url).await;
                        return;
                    }
                }
                Err(e) => {
                    warn!("Job {} Direct Unpack panicked ({}), trying normal extraction", job_id, e);
                    if let Err(e2) = Self::extract_archives(&temp_path, nzb_password.as_deref()).await {
                        self.fail_job(job_id, &format!("RAR extraction failed: {}", e2), &webhook_url).await;
                        return;
                    }
                }
            }
        } else {
            // Direct Unpack disabled or no RAR files — extract after download+PAR2 complete.
            match Self::extract_archives(&temp_path, nzb_password.as_deref()).await {
                Ok(extracted) => { if extracted { info!("Job {} archive extraction successful", job_id); } }
                Err(e) => {
                    self.fail_job(job_id, &format!("Archive extraction failed: {}", e), &webhook_url).await;
                    return;
                }
            }
        }

        // Deobfuscate any media files with random-looking names
        Self::deobfuscate_files(&temp_path, &job_name).await;

        // Move completed files from temp to destination
        let final_files = match super::completed::move_completed(&temp_path, &dest_path).await {
            Ok(files) => files,
            Err(e) if e.kind() == std::io::ErrorKind::InvalidData => {
                self.fail_job(job_id, &e.to_string(), &webhook_url).await;
                return;
            }
            Err(e) => {
                self.pause_storage(job_id, &format!("Failed to move completed files: {}", e))
                    .await;
                return;
            }
        };

        // Mark completed
        let completed_at = Utc::now();
        let final_bytes = downloaded_bytes.load(Ordering::Relaxed);
        let (name, category, destination) = {
            let mut jobs = self.jobs.write().await;
            if let Some(job) = jobs.get_mut(&job_id) {
                if job.status == JobStatus::Cancelled {
                    return;
                }
                if let Err(e) = self.db.update_job_status(
                    &job_id,
                    &JobStatus::Completed,
                    None,
                    None,
                    Some(completed_at),
                ) {
                    error!("Could not commit terminal state for {job_id}: {e}");
                    self.control.set_paused(true);
                    return;
                }
                job.speed_bps = 0;
                job.status = JobStatus::Completed;
                job.completed_at = Some(completed_at);
                job.progress = 100.0;
                job.downloaded_bytes = final_bytes;
                (job.name.clone(), job.category.clone(), job.destination.clone())
            } else { return; }
        };

        let _ = self
            .db
            .update_job_progress(&job_id, 100.0, final_bytes, total_bytes, 0);
        let _ = tokio::fs::remove_dir_all(&temp_path).await;
        info!("Job {} completed successfully", job_id);

        self.webhook_client.send(&webhook_url, &WebhookPayload {
            id: job_id,
            status: WebhookEvent::JobCompleted.status_str(),
            name, category,
            destination: destination.clone(),
            path: destination.or_else(|| Some(dest_dir.clone())),
            error: None,
            retriable: false,
            timestamp: Utc::now(),
            files: final_files,
        }).await;
    }

    /// Global pause and preemption park the task in memory. Individual
    /// pauses release the slot and cache for other work. On resume the
    /// same ID continues from its last committed prefix.
    async fn wait_for_job(
        control: &Arc<DownloadControl>,
        jobs: &JobStore,
        jid: Uuid,
        before_fetch: Option<&PriorityQueue>,
    ) -> bool {
        loop {
            if control.is_paused() {
                control.wait_if_paused().await;
                continue;
            }
            let status = {
                let j = jobs.read().await;
                j.get(&jid).map(|x| (x.status.clone(), before_fetch.is_some_and(|q| q.is_preempted(jid))))
            };
            match status {
                Some((JobStatus::Downloading, false)) => return false,
                Some((JobStatus::Paused, _)) => {
                    // Serialize with resume_job. Once this marker is cleared,
                    // resume must enqueue the task instead of waking it.
                    let mut jobs = jobs.write().await;
                    if let Some(job) = jobs.get_mut(&jid) {
                        if job.status == JobStatus::Downloading {
                            continue;
                        }
                        if job.status == JobStatus::Paused {
                            job.started_at = None;
                        }
                    }
                    return true;
                }
                Some((JobStatus::Downloading, true)) => {
                    tokio::time::sleep(Duration::from_millis(150)).await;
                }
                _ => return true,
            }
        }
    }

    async fn write_segment(
        prefix: &mut Prefix,
        path: &Path,
        data: &[u8],
        control: &Arc<DownloadControl>,
        jobs: &JobStore,
        jid: Uuid,
    ) -> Result<(), String> {
        control.throttle(data.len() as u64).await;
        for attempt in 0.. {
            // Finish already received bytes and release the cache permit
            // before yielding. Explicit pauses and cancellation still win.
            if Self::wait_for_job(control, jobs, jid, None).await {
                return Err("Cancelled".into());
            }
            match prefix.append(path, data).await {
                Ok(()) => return Ok(()),
                Err(e) => {
                    if !storage::backoff(&e, attempt).await {
                        return Err(Self::disk_err("Write", path, &e));
                    }
                }
            }
        }
        unreachable!()
    }

    /// Tag ENOSPC/EDQUOT distinctly so the job is *paused* (partial files
    /// kept) instead of failed+wiped — a transient full disk shouldn't nuke
    /// a nearly-complete download (SABnzbd pause-on-disk-full).
    fn disk_err(op: &str, path: &Path, e: &std::io::Error) -> String {
        match e.raw_os_error() {
            Some(28) | Some(122) => format!("DISKFULL:{} {:?}: {}", op, path, e),
            _ => format!("STORAGE:{} error {:?}: {}", op, path, e),
        }
    }

    /// Fetch a single segment with full retry logic.
    async fn fetch_segment(
        pool: Arc<NntpPool>, msg_id: String, seg_num: u32,
        counter: Arc<AtomicU64>, groups: Vec<String>,
        publish_date: Option<DateTime<Utc>>,
    ) -> Result<(u32, Vec<u8>), SegmentFailure> {
        const MAX_RETRIES: u32 = 6;
        // Mirrors SABnzbd's `max_art_tries=3`. Even 423/430 can be transient under
        // server load (dropped connections, overload); give them a few retries before
        // declaring the article permanently missing.
        const MAX_MISSING_TRIES: u32 = 3;
        let mut last_err = String::new();
        let mut is_missing = false;
        let mut unavailable = false;
        let mut missing_attempts: u32 = 0;

        for attempt in 0..MAX_RETRIES {
            if attempt > 0 {
                let base_ms = 500 * (1 << attempt.min(4));
                let jitter = rand::thread_rng().gen_range(0..500);
                tokio::time::sleep(Duration::from_millis(base_ms + jitter)).await;
            }

            let raw_body = match pool.fetch_article(&msg_id, &groups, publish_date).await {
                Ok(b) => {
                    unavailable = false;
                    b
                }
                Err(e) => {
                    if let AppError::ArticleMissing(err_str) = e {
                        missing_attempts += 1;
                        last_err = format!(
                            "Article missing for segment {} (missing attempt {}/{}): {}",
                            seg_num, missing_attempts, MAX_MISSING_TRIES, err_str,
                        );
                        if missing_attempts >= MAX_MISSING_TRIES {
                            is_missing = true;
                            break;
                        }
                        continue;
                    }
                    if !pool.available() {
                        return Err(SegmentFailure::Unavailable);
                    }
                    unavailable = true;
                    continue;
                }
            };

            if is_dmca_content(&raw_body) {
                is_missing = true;
                last_err = format!("DMCA/takedown detected for segment {}", seg_num);
                break;
            }

            match decode_yenc(&raw_body) {
                Ok(result) => {
                    if result.crc_valid {
                        counter.fetch_add(result.data.len() as u64, Ordering::Relaxed);
                        return Ok((seg_num, result.data));
                    }
                    last_err = format!("CRC32 mismatch for segment {} (attempt {})", seg_num, attempt + 1);
                    continue;
                }
                Err(e) => {
                    let err_str = e.to_string();
                    if err_str.contains("DMCA") || err_str.contains("takedown") {
                        is_missing = true;
                        last_err = format!("DMCA for segment {}: {}", seg_num, err_str);
                        break;
                    }
                    last_err = format!("yEnc decode error segment {} (attempt {}): {}", seg_num, attempt + 1, e);
                    continue;
                }
            }
        }

        Err(if is_missing {
            SegmentFailure::Missing(last_err)
        } else if unavailable {
            SegmentFailure::Unavailable
        } else {
            SegmentFailure::Corrupt(last_err)
        })
    }

    async fn find_first_rar(dir: &Path) -> Option<PathBuf> {
        let mut read_dir = tokio::fs::read_dir(dir).await.ok()?;
        let mut first_plain: Option<PathBuf> = None;
        let mut first_part01: Option<PathBuf> = None;

        while let Ok(Some(entry)) = read_dir.next_entry().await {
            let name = entry.file_name().to_string_lossy().to_string();
            let lower = name.to_lowercase();
            if lower.ends_with(".rar") {
                if !lower.contains(".part") {
                    return Some(entry.path());
                } else if lower.contains(".part01.rar") || lower.contains(".part001.rar") {
                    first_part01 = Some(entry.path());
                } else if first_plain.is_none() {
                    first_plain = Some(entry.path());
                }
            }
        }
        first_part01.or(first_plain)
    }

    async fn find_first_zip(dir: &Path) -> Option<PathBuf> {
        let mut read_dir = tokio::fs::read_dir(dir).await.ok()?;
        while let Ok(Some(entry)) = read_dir.next_entry().await {
            if entry.file_name().to_string_lossy().to_lowercase().ends_with(".zip") {
                return Some(entry.path());
            }
        }
        None
    }

    async fn cleanup_archives(dir: &Path) {
        let Ok(mut read_dir) = tokio::fs::read_dir(dir).await else { return };
        while let Ok(Some(entry)) = read_dir.next_entry().await {
            let lower = entry.file_name().to_string_lossy().to_lowercase();
            let remove = lower.ends_with(".rar")
                || lower.ends_with(".zip")
                || lower.ends_with(".par2")
                || lower.ends_with(".nfo")
                || lower.ends_with(".sfv")
                || lower.ends_with(".nzb")
                || (lower.len() > 4
                    && lower.chars().rev().take(2).all(|c| c.is_ascii_digit())
                    && lower.chars().rev().nth(2) == Some('r')
                    && lower.chars().rev().nth(3) == Some('.'));
            if remove { let _ = tokio::fs::remove_file(entry.path()).await; }
        }
    }

    /// Locate the base `.par2` file (preferring the non-`.vol` one).
    async fn find_base_par2(dir: &Path) -> Option<PathBuf> {
        let mut best: Option<PathBuf> = None;
        let mut any: Option<PathBuf> = None;
        if let Ok(mut rd) = tokio::fs::read_dir(dir).await {
            while let Ok(Some(entry)) = rd.next_entry().await {
                let lower = entry.file_name().to_string_lossy().to_lowercase();
                if lower.ends_with(".par2") {
                    if !lower.contains(".vol") {
                        best = Some(entry.path());
                        break;
                    }
                    any.get_or_insert_with(|| entry.path());
                }
            }
        }
        best.or(any)
    }

    /// Run par2repair once and classify what it reported.
    async fn par2_run(dir: &Path) -> Result<Par2Outcome, String> {
        let par2_file = Self::find_base_par2(dir).await.ok_or_else(|| {
            "post incomplete: PAR2 index file missing (upload damaged or taken down)"
                .to_string()
        })?;
        info!("Running par2repair with: {}", par2_file.display());
        let output = tokio::process::Command::new("par2repair")
            .arg(&par2_file)
            .current_dir(dir)
            .output()
            .await
            .map_err(|e| format!("Failed to execute par2repair: {}", e))?;

        let stdout = String::from_utf8_lossy(&output.stdout);
        let stderr = String::from_utf8_lossy(&output.stderr);
        let success = output.status.success();
        let outcome = classify_par2_output(&stdout, success);
        if outcome == Par2Outcome::Failed {
            error!(
                "par2repair failed (exit {:?}): {}\n{}",
                output.status.code(),
                stdout.trim(),
                stderr.trim()
            );
        }
        Ok(outcome)
    }

    /// Verify/repair with par2, fetching only as many recovery volumes as the
    /// tool says are missing — smallest-block-count volumes first — instead of
    /// blindly downloading every `.vol` file. Mirrors SABnzbd's postproc
    /// re-add loop (`postproc.py:452-456`). `par2_volumes` are NZB files not
    /// yet on disk.
    async fn par2_repair_with_volumes(
        &self,
        temp_path: &Path,
        par2_volumes: &[&crate::models::nzb::NzbFile],
        publish_date: Option<DateTime<Utc>>,
    ) -> Result<(), String> {
        // Volumes still available to fetch, fewest recovery blocks first so we
        // pull the least recovery data needed to cover the deficit.
        let mut remaining: Vec<&crate::models::nzb::NzbFile> = par2_volumes.to_vec();
        remaining.sort_by_key(|f| recovery_blocks_in_volume(&f.filename).unwrap_or(u32::MAX));

        const MAX_ROUNDS: usize = 8;
        for round in 0..MAX_ROUNDS {
            match Self::par2_run(temp_path).await? {
                Par2Outcome::NotNeeded => {
                    if round == 0 {
                        info!("PAR2 verification passed");
                    }
                    return Ok(());
                }
                Par2Outcome::Repaired => {
                    info!("PAR2 repair successful");
                    return Ok(());
                }
                Par2Outcome::Failed => {
                    return Err("par2 reported an unrecoverable error".to_string());
                }
                Par2Outcome::NeedMoreBlocks(needed) => {
                    if remaining.is_empty() {
                        return Err(format!(
                            "needs {} more recovery blocks but no PAR2 volumes remain",
                            needed
                        ));
                    }
                    let mut acquired = 0u32;
                    let mut fetched_any = false;
                    while acquired < needed && !remaining.is_empty() {
                        let vol = remaining.remove(0);
                        let blocks = recovery_blocks_in_volume(&vol.filename).unwrap_or(0);
                        if self.download_nzb_file(vol, temp_path, publish_date).await? {
                            acquired += blocks;
                            fetched_any = true;
                            info!(
                                "Fetched PAR2 volume {} (+{} blocks, {}/{} needed)",
                                vol.filename, blocks, acquired, needed
                            );
                        } else {
                            warn!("Failed to fetch PAR2 volume {}", vol.filename);
                        }
                    }
                    if !fetched_any {
                        return Err(format!(
                            "needs {} more recovery blocks but no volume could be fetched",
                            needed
                        ));
                    }
                }
            }
        }
        Err("PAR2 repair did not converge after maximum rounds".to_string())
    }

    /// Download a single NZB file (used for on-demand PAR2 volumes) into
    /// `dir`, writing only CRC-valid segments in order. Returns true if the
    /// file was written. Reserves cache budget like the main download path.
    async fn download_nzb_file(
        &self,
        file: &crate::models::nzb::NzbFile,
        dir: &Path,
        publish_date: Option<DateTime<Utc>>,
    ) -> Result<bool, String> {
        let bytes: usize = file.segments.iter().map(|s| s.bytes as usize).sum();
        let _reservation = self.article_cache.reserve(bytes).await;

        let mut data: Vec<(u32, Vec<u8>)> = Vec::new();
        for seg in &file.segments {
            self.control.wait_if_paused().await;
            let raw = match self
                .nntp_pool
                .fetch_article(&seg.message_id, &file.groups, publish_date)
                .await
            {
                Ok(raw) => raw,
                Err(AppError::ArticleMissing(_)) => return Ok(false),
                Err(_) => return Err(PROVIDER_UNAVAILABLE.into()),
            };
            if let Ok(result) = decode_yenc(&raw) {
                if result.crc_valid {
                    self.control.throttle(result.data.len() as u64).await;
                    self.control.wait_if_paused().await;
                    data.push((seg.number, result.data));
                }
            }
        }
        if data.is_empty() {
            return Ok(false);
        }
        data.sort_by_key(|(n, _)| *n);
        let dest_file = dir.join(&file.filename);
        Ok(match tokio::fs::File::create(&dest_file).await {
            Ok(mut f) => {
                for (_, d) in &data {
                    if f.write_all(d).await.is_err() {
                        return Ok(false);
                    }
                }
                f.flush().await.is_ok()
            }
            Err(_) => false,
        })
    }

    async fn extract_archives(dest_path: &Path, password: Option<&str>) -> Result<bool, String> {
        if let Some(rar_file) = Self::find_first_rar(dest_path).await {
            info!("Extracting RAR archive: {}", rar_file.display());
            let mut cmd = tokio::process::Command::new("unrar");
            cmd.kill_on_drop(true);
            cmd.args(["x", "-y", "-o+"]);
            if let Some(pw) = password { cmd.arg(format!("-p{}", pw)); } else { cmd.arg("-p-"); }
            cmd.arg(&rar_file);
            cmd.arg(format!("{}/", dest_path.display()));
            let output = cmd.output().await.map_err(|e| format!("Failed to execute unrar: {}", e))?;

            if !output.status.success() {
                let stderr = String::from_utf8_lossy(&output.stderr);
                let stdout = String::from_utf8_lossy(&output.stdout);
                return Err(format!("RAR extraction failed: {} {}", stdout.trim(), stderr.trim()));
            }

            info!("RAR extraction complete, cleaning up archive files");
            Self::cleanup_archives(dest_path).await;
            return Ok(true);
        }

        if let Some(zip_file) = Self::find_first_zip(dest_path).await {
            info!("Extracting ZIP archive: {}", zip_file.display());
            let mut cmd = tokio::process::Command::new("7z");
            cmd.args(["x", "-y", "-bd"]);
            cmd.arg(format!("-o{}", dest_path.display()));
            if let Some(pw) = password { cmd.arg(format!("-p{}", pw)); }
            cmd.arg(&zip_file);
            let output = cmd.output().await.map_err(|e| format!("Failed to execute 7z: {}", e))?;

            if !output.status.success() {
                let stderr = String::from_utf8_lossy(&output.stderr);
                let stdout = String::from_utf8_lossy(&output.stdout);
                return Err(format!("ZIP extraction failed: {} {}", stdout.trim(), stderr.trim()));
            }

            info!("ZIP extraction complete, cleaning up archive files");
            Self::cleanup_archives(dest_path).await;
            return Ok(true);
        }

        Ok(false)
    }

    /// Returns true if the filename stem looks obfuscated (random characters, no real words).
    /// Common patterns: all alphanumeric with no dots or separators, 10+ chars, no recognizable words.
    pub fn is_obfuscated(filename: &str) -> bool {
        // Only consider media file extensions
        const MEDIA_EXTENSIONS: &[&str] = &[
            "mkv", "mp4", "avi", "mov", "wmv", "flv", "m4v", "ts", "m2ts",
            "mp3", "flac", "aac", "ogg", "m4a", "wav",
        ];

        let path = std::path::Path::new(filename);
        let ext = match path.extension().and_then(|e| e.to_str()) {
            Some(e) => e.to_lowercase(),
            None => return false,
        };

        if !MEDIA_EXTENSIONS.contains(&ext.as_str()) {
            return false;
        }

        let stem = match path.file_stem().and_then(|s| s.to_str()) {
            Some(s) => s,
            None => return false,
        };

        // Too short to be obfuscated
        if stem.len() < 8 {
            return false;
        }

        // If it contains spaces, dots, underscores or dashes it's probably a real name
        if stem.contains(' ') || stem.contains('.') || stem.contains('_') || stem.contains('-') {
            return false;
        }

        // Check character distribution: obfuscated names are often mixed case alphanumeric
        // with no separator characters at all
        let alpha_count = stem.chars().filter(|c| c.is_alphabetic()).count();
        let digit_count = stem.chars().filter(|c| c.is_ascii_digit()).count();
        let total = stem.len();

        // Must be fully alphanumeric
        if alpha_count + digit_count != total {
            return false;
        }

        // If there are digits mixed in among letters in a random-looking way (not just a year etc.)
        // and the name is long enough, treat as obfuscated
        let has_digits = digit_count > 0;
        let has_upper = stem.chars().any(|c| c.is_uppercase());
        let has_lower = stem.chars().any(|c| c.is_lowercase());

        // Mixed case + digits + no separators + length >= 10 → very likely obfuscated
        if total >= 10 && has_digits && has_upper && has_lower {
            return true;
        }

        // All-lowercase or all-uppercase + length >= 15 + no separators → obfuscated
        if total >= 15 && !has_digits && (has_upper != has_lower) {
            return true;
        }

        false
    }

    /// Scan `dir` for media files with obfuscated names and rename them using `job_name`.
    /// If multiple obfuscated files are found, append an index suffix.
    pub async fn deobfuscate_files(dir: &Path, job_name: &str) {
        let Ok(mut read_dir) = tokio::fs::read_dir(dir).await else { return };

        let mut obfuscated: Vec<PathBuf> = Vec::new();
        while let Ok(Some(entry)) = read_dir.next_entry().await {
            if entry.path().is_file() {
                let name = entry.file_name().to_string_lossy().to_string();
                if Self::is_obfuscated(&name) {
                    obfuscated.push(entry.path());
                }
            }
        }

        if obfuscated.is_empty() {
            return;
        }

        info!("Deobfuscation: found {} obfuscated file(s), renaming using job name '{}'", obfuscated.len(), job_name);

        // Sanitize job_name for use as a filename
        let safe_name: String = job_name.chars().map(|c| match c {
            '/' | '\\' | ':' | '*' | '?' | '<' | '>' | '|' | '"' => '_',
            _ => c,
        }).collect();

        for (i, path) in obfuscated.iter().enumerate() {
            let ext = path.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
            let new_name = if obfuscated.len() == 1 {
                format!("{}.{}", safe_name, ext)
            } else {
                format!("{}.part{:02}.{}", safe_name, i + 1, ext)
            };
            let new_path = path.parent().unwrap_or(dir).join(&new_name);
            match tokio::fs::rename(path, &new_path).await {
                Ok(()) => info!("Deobfuscated: {} -> {}", path.file_name().unwrap_or_default().to_string_lossy(), new_name),
                Err(e) => warn!("Deobfuscation rename failed for {}: {}", path.display(), e),
            }
        }
    }

    /// Keep the verified file prefixes and re-queue from them on explicit resume.
    async fn pause_storage(&self, job_id: Uuid, error_msg: &str) {
        if let Err(err) = self.control.persist_pause(&self.db, true) {
            warn!("Could not persist global disk pause: {}", err);
        }
        let msg = error_msg.trim_start_matches("DISKFULL:").trim();
        warn!("Job {} paused — storage: {}", job_id, msg);
        let display = format!("Paused: storage unavailable or full ({})", msg);
        let mut jobs = self.jobs.write().await;
        let Some(job) = jobs.get_mut(&job_id) else {
            return;
        };
        if job.status == JobStatus::Cancelled {
            return;
        }
        if let Err(err) =
            self.db
                .update_job_status(&job_id, &JobStatus::Paused, Some(&display), None, None)
        {
            warn!("Could not persist disk pause for job {}: {}", job_id, err);
        }
        job.status = JobStatus::Paused;
        job.error = Some(display);
        job.started_at = None;
        job.speed_bps = 0;
    }

    /// Fail a job caused by the RELEASE itself (bad NZB, missing articles,
    /// PAR2/RAR failure). The backend may blacklist the release.
    async fn fail_job(&self, job_id: Uuid, error_msg: &str, webhook_url: &str) {
        self.fail_job_classified(job_id, error_msg, false, webhook_url).await;
    }

    /// Fail a job caused by INFRASTRUCTURE / local IO (disk full, write error,
    /// unwritable mount, bad destination, dropped queue). Marks the failure
    /// retriable so the backend does NOT blacklist the release.
    async fn fail_job_infra(&self, job_id: Uuid, error_msg: &str, webhook_url: &str) {
        self.fail_job_classified(job_id, error_msg, true, webhook_url).await;
    }

    async fn fail_job_classified(
        &self, job_id: Uuid, error_msg: &str, retriable: bool, webhook_url: &str,
    ) {
        error!("Job {} failed (retriable={}): {}", job_id, retriable, error_msg);
        let completed_at = Utc::now();
        let (name, category, destination) = {
            let mut jobs = self.jobs.write().await;
            if let Some(job) = jobs.get_mut(&job_id) {
                if job.status == JobStatus::Cancelled {
                    return;
                }
                if let Err(e) = self.db.update_job_status(
                    &job_id,
                    &JobStatus::Failed,
                    Some(error_msg),
                    None,
                    Some(completed_at),
                ) {
                    error!("Could not commit terminal state for {job_id}: {e}");
                    self.control.set_paused(true);
                    return;
                }
                job.speed_bps = 0;
                job.status = JobStatus::Failed;
                job.error = Some(error_msg.to_string());
                job.completed_at = Some(completed_at);
                (job.name.clone(), job.category.clone(), job.destination.clone())
            } else { return; }
        };

        self.webhook_client.send(webhook_url, &WebhookPayload {
            id: job_id,
            status: WebhookEvent::JobFailed.status_str(),
            name: name.clone(), category,
            destination: destination.clone(), path: destination,
            error: Some(error_msg.to_string()),
            retriable,
            timestamp: Utc::now(),
            files: Vec::new(),
        }).await;

        let download_dir = self.config.download.directory.join(&name);
        if download_dir.exists() {
            match tokio::fs::remove_dir_all(&download_dir).await {
                Ok(_) => info!("Cleaned up failed download directory: {}", download_dir.display()),
                Err(e) => warn!("Failed to clean up directory {}: {}", download_dir.display(), e),
            }
        }
        // Mid-failure (e.g. ENOSPC during write) leaves partial files in the
        // per-job temp dir. The success path deletes it after the move; on
        // failure the move never runs so we have to clean up here too,
        // otherwise these dirs accumulate until the disk is full.
        let temp_dir = self.config.download.temp_directory.join(job_id.to_string());
        if temp_dir.exists() {
            match tokio::fs::remove_dir_all(&temp_dir).await {
                Ok(_) => info!("Cleaned up failed temp directory: {}", temp_dir.display()),
                Err(e) => warn!("Failed to clean up temp dir {}: {}", temp_dir.display(), e),
            }
        }
    }
}

#[cfg(test)]
mod disk_tests {
    use super::*;

    #[test]
    fn directory_creation_distinguishes_capacity_from_permissions() {
        for code in [28, 122, 13] {
            let error = std::io::Error::from_raw_os_error(code);
            let reason = DownloadWorker::disk_err("Create directory", Path::new("tmp"), &error);
            assert_eq!(reason.starts_with("DISKFULL:"), code != 13);
        }
    }
}
