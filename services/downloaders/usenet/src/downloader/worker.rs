mod articles;
mod processing;
use super::archive;
use super::{
    resume::{Checks, Prefix},
    storage,
};
use crate::config::Config;
use crate::db::{Database, SavedPrefix};
use crate::downloader::cache::ArticleCache;
use crate::downloader::nntp_client::NntpPool;
use crate::downloader::nzb_parser::parse_nzb;
use crate::downloader::par2file::{recovery_blocks_in_volume, Par2Outcome, Report};
use crate::models::job::{Job, JobStatus};
use crate::models::processing::{Phase, Processing};
use articles::{Articles, Reader};
use chrono::{DateTime, Utc};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;
use streamarr_downloader_common::control::DownloadControl;
use streamarr_downloader_common::destination;
use streamarr_downloader_common::queue::{PriorityQueue, Slot};
use streamarr_downloader_common::service::Downloader;
use streamarr_downloader_common::webhooks::{WebhookClient, WebhookEvent, WebhookPayload};
use streamarr_downloader_common::vpn::{Access, Dialer, Resources};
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

// Only idle connections can exist when we hold the exclusive policy lease.
// Close them before acknowledging a change, even if the queue is paused.
#[derive(Default)]
pub struct ProviderPool(std::sync::Mutex<std::sync::Weak<NntpPool>>);

impl Resources for ProviderPool {
    const RECONNECT_STALE_TUNNEL: bool = true;

    fn connections(&self) -> usize {
        self.0
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .upgrade()
            .map_or(0, |pool| pool.active_connections())
    }

    async fn shutdown(&mut self) {
        let pool = self
            .0
            .get_mut()
            .unwrap_or_else(|e| e.into_inner())
            .upgrade();
        if let Some(pool) = pool {
            pool.disconnect().await;
        }
    }
}

type NetworkLease = Arc<streamarr_downloader_common::vpn::Lease<ProviderPool>>;

pub type JobStore = Arc<RwLock<HashMap<Uuid, Job>>>;

#[derive(Clone)]
pub struct DownloadWorker {
    config: Config,
    service: Arc<Downloader<ProviderPool>>,
    jobs: JobStore,
    db: Arc<Database>,
    nntp_pool: Arc<NntpPool>,
    network_generation: Option<u64>,
    webhook_client: Arc<WebhookClient>,
    article_cache: ArticleCache,
    space: storage::Space,
    postprocessing: processing::Postprocessing,
}

async fn loop_restore(
    saved: Option<SavedPrefix>,
    path: &Path,
    count: usize,
    written: &AtomicU64,
    checks: &Checks,
) -> Result<Prefix, String> {
    let Some(record) = saved else {
        return Ok(Prefix::default());
    };
    let mut check = checks.start();
    for attempt in 0.. {
        match Prefix::restore(record, path, count, &mut check).await {
            Ok(p) => {
                // A missing or corrupt prefix has also finished verification.
                // Deduct only the bytes that must actually be fetched again.
                check.advance(record.bytes);
                if p.bytes == 0 {
                    written.fetch_sub(record.bytes, Ordering::Relaxed);
                }
                return Ok(p);
            }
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
        service: Arc<Downloader<ProviderPool>>,
        jobs: JobStore,
        db: Arc<Database>,
        webhook_client: Arc<WebhookClient>,
    ) -> Self {
        let nntp_pool = Self::pool(&config, &service.control, Dialer::Blocked);
        let article_cache = ArticleCache::new(config.download.article_cache_mb * 1024 * 1024);
        Self {
            config,
            service,
            jobs,
            db,
            nntp_pool,
            network_generation: None,
            webhook_client,
            article_cache,
            space: storage::Space::default(),
            postprocessing: processing::Postprocessing::default(),
        }
    }

    fn pool(config: &Config, control: &Arc<DownloadControl>, dialer: Dialer) -> Arc<NntpPool> {
        let timeout = Duration::from_secs(config.nntp.timeout_secs);
        Arc::new(
            NntpPool::with_backups(
                config.usenet.clone(),
                config.backup_servers.clone(),
                timeout,
                dialer,
            )
            .with_control(control),
        )
    }

    pub async fn run(mut self) {
        let mut active = tokio::task::JoinSet::new();
        let defaults = self.config.clone();
        // Open sockets on demand. A startup fan-out would race the previous
        // VPN session and delay the first job behind the slowest handshake.
        let mut keepalive = tokio::time::interval(Duration::from_secs(60));
        keepalive.tick().await;
        loop {
            self.service.control.wait_if_paused().await;
            let lease = self.service.network.acquire().await;
            let ready = lease.ready()
                && defaults
                    .usenet
                    .provider()
                    .is_some_and(|(provider, settings)| {
                        self.apply_settings(&defaults, provider, settings, &lease);
                        self.nntp_pool.available()
                    });
            if let Some(slot) = self.service.queue.next(
                self.config.download.max_concurrent_jobs,
                ready && !self.service.control.is_paused(),
            ) {
                let worker = self.clone();
                active.spawn(async move {
                    worker.process_job(slot, Arc::new(lease)).await;
                });
                continue;
            }

            drop(lease);

            // Even a full queue wakes immediately for a playback request.
            tokio::select! {
                done = active.join_next(), if !active.is_empty() => {
                    if let Some(Err(e)) = done {
                        error!("Download task failed: {e}");
                    }
                }
                _ = self.service.queue.changed() => {}
                _ = keepalive.tick() => {
                    let lease = self.service.network.acquire().await;
                    if ready && lease.ready() && Some(lease.generation()) == self.network_generation {
                        let pool = self.nntp_pool.clone();
                        tokio::spawn(async move {
                            let _lease = lease;
                            pool.keepalive_all().await;
                        });
                    }
                }
                _ = tokio::time::sleep(Duration::from_secs(2)), if !self.service.queue.is_empty() => {}
            }
        }
    }

    fn apply_settings(
        &mut self,
        defaults: &Config,
        provider: crate::config::UsenetConfig,
        settings: crate::config::JobSettings,
        access: &Access<ProviderPool>,
    ) {
        // Pipeline depth is a job setting. A second pool for the same provider
        // would duplicate its connection allowance while old jobs drain.
        settings.apply(&mut self.config, defaults);
        if self.config.usenet != provider
            || self.network_generation != Some(access.generation())
        {
            self.config.usenet = provider;
            // Each in-flight job holds its previous pool until it finishes.
            self.nntp_pool = Self::pool(&self.config, &self.service.control, access.dialer());
            self.network_generation = Some(access.generation());
            *access.resources.0.lock().unwrap_or_else(|e| e.into_inner()) =
                Arc::downgrade(&self.nntp_pool);
        }
    }

    /// Requeue an interrupted transfer from the last durable checkpoint.
    /// A pause may already have been resumed while a reader was shutting
    /// down. Serialize with the API so exactly one task owns the next attempt.
    async fn defer_job(&self, id: Uuid, reason: Option<&str>) {
        let mut jobs = self.jobs.write().await;
        let Some(job) = jobs.get_mut(&id) else { return };
        let status = match job.status {
            JobStatus::Downloading => JobStatus::Queued,
            JobStatus::Paused => JobStatus::Paused,
            _ => return,
        };
        if let Err(e) = self.db.update_job_status(&id, &status, reason, None, None) {
            error!("Cannot preserve deferred job {id}: {e}");
            self.service.control.set_paused(true);
        }
        job.status = status;
        job.started_at = None;
        job.speed_bps = 0;
        job.error = reason.map(str::to_owned);
        job.processing = None;
        if job.status == JobStatus::Queued {
            if reason.is_some() {
                warn!("Keeping job {id} queued until NNTP recovers");
            }
            self.service.queue.push(job.entry());
        }
    }

    async fn process_job(&self, slot: Slot, lease: NetworkLease) {
        let job_id = slot.job_id;
        info!("Starting download for job {}", job_id);

        if self.config.download.propagation_delay_secs > 0 {
            info!("Job {} waiting {}s for propagation", job_id, self.config.download.propagation_delay_secs);
            tokio::time::sleep(Duration::from_secs(self.config.download.propagation_delay_secs)).await;
        }

        let (raw_destination, job_name) = {
            let mut jobs = self.jobs.write().await;
            let job = match jobs.get_mut(&job_id) {
                Some(j) => j,
                None => {
                    warn!("Job {} not found in memory, attempting webhook from DB record", job_id);
                    drop(jobs);
                    if self.db.get_job(&job_id).ok().flatten().is_some() {
                        self.fail_job_infra(job_id, "Job dropped from in-memory queue").await;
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
                self.service.control.set_paused(true);
                self.service.queue.push(job.entry());
                return;
            }
            job.status = JobStatus::Downloading;
            job.processing = None;
            job.error = None;
            job.started_at = Some(started);
            job.speed_bps = 0;
            (job.destination.clone(), job.name.clone())
        };

        let dest_dir = match destination::resolve(
            &self.config.download.directory,
            raw_destination.as_deref(),
            Some(&job_name),
        ) {
            Ok(p) => p.to_string_lossy().into_owned(),
            Err(e) => {
                self.fail_job_infra(job_id, &format!("Invalid destination: {}", e)).await;
                return;
            }
        };

        // Keep large descriptors out of the scheduler and the async runtime.
        // On retry read the original payload again, even if its URL has expired.
        let db = self.db.clone();
        let parsed = tokio::task::spawn_blocking(move || {
            let xml = db.nzb_content(job_id)?;
            let saved = db.prefixes(job_id)?;
            let parts = db.pending_parts(job_id, &saved).unwrap_or_else(|error| {
                warn!(%error, "Continuing from the last file checkpoints");
                HashMap::new()
            });
            Ok::<_, rusqlite::Error>((parse_nzb(&xml), saved, parts))
        }).await;
        let (nzb, mut checkpoints, mut parts) = match parsed {
            Ok(Ok((Ok(nzb), saved, parts))) => (nzb, saved, parts),
            Ok(Ok((Err(e), _, _))) => {
                self.fail_job(job_id, &format!("NZB parse error: {e}")).await;
                return;
            }
            Ok(Err(_)) | Err(_) => {
                self.pause_storage(job_id, "Cannot load stored NZB").await;
                return;
            }
        };

        let publish_date: Option<DateTime<Utc>> = nzb.publish_date;
        if !self.nntp_pool.within_retention(publish_date) {
            self.fail_job(job_id, "Outside retention on all configured providers").await;
            return;
        }

        // --- Pre-check: STAT a sample of segments to detect dead/DMCA'd releases ---
        if Self::wait_for_job(&self.service.control, &self.jobs, job_id, Some(&self.service.queue)).await {
            return;
        }
        if checkpoints.is_empty() && parts.is_empty() {
            let data_files: Vec<_> = nzb.files.iter().filter(|f| !f.is_par2()).collect();
            let ids: Vec<String> = data_files.iter()
                .flat_map(|f| f.segments.iter().map(|s| s.message_id.clone()))
                .collect();
            let groups: Vec<String> = data_files.first()
                .map(|f| f.groups.clone())
                .unwrap_or_default();
            match self.nntp_pool.pre_check(&ids, &groups).await {
                Ok((missing, sampled)) if sampled > 0 => {
                    let pct = (missing as f64 / sampled as f64) * 100.0;
                    if pct > 50.0 && self.nntp_pool.server_count() == 1 {
                        self.fail_job(
                            job_id,
                            &format!("Pre-check failed: {}/{} sampled articles missing ({:.0}%) — release is likely dead or DMCA'd", missing, sampled, pct),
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
                    self.defer_job(job_id, Some(PROVIDER_UNAVAILABLE)).await;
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
            self.fail_job(job_id, "Ambiguous NZB filenames")
                .await;
            return;
        }
        let split = match archive::Split7z::from_names(nzb.files.iter().map(|file| file.filename.as_str())) {
            Ok(split) => split,
            Err(e) => {
                self.fail_job(job_id, &format!("Archive extraction failed: {e}")).await;
                return;
            }
        };
        let (essential_files, par2_volumes) = nzb.split_par2_volumes();
        // Only credit records belonging to this NZB. The parts index
        // excludes every article already covered by an ordered checkpoint.
        let lengths: HashMap<_, _> = essential_files
            .iter()
            .map(|file| (file.filename.as_str(), file.segments.len()))
            .collect();
        parts.retain(|name, saved| {
            let Some(len) = lengths.get(name.as_str()) else {
                return false;
            };
            saved.retain(|idx, _| idx < len);
            !saved.is_empty()
        });
        let checkpoint_bytes = essential_files
            .iter()
            .filter_map(|file| checkpoints.get(&file.filename))
            .map(|record| record.bytes);
        let Some(saved_bytes) = checkpoint_bytes
            .clone()
            .chain(
                parts
                    .values()
                    .flat_map(|segments| segments.values().copied()),
            )
            .try_fold(0u64, u64::checked_add)
        else {
            self.pause_storage(job_id, "Invalid saved byte count").await;
            return;
        };
        let check_total = checkpoint_bytes.sum();
        let percent = move |bytes: u64| {
            if total_bytes == 0 {
                0.0
            } else {
                100.0 * bytes as f64 / total_bytes as f64
            }
        };
        if let Some(job) = self.jobs.write().await.get_mut(&job_id) {
            job.total_bytes = total_bytes;
            job.downloaded_bytes = saved_bytes;
            job.progress = percent(saved_bytes);
        }

        let dest_path = PathBuf::from(&dest_dir);
        let temp_path = self.config.download.temp_directory.join(job_id.to_string());

        if nzb.files.iter().any(|f| f.filename == archive::STAGE) {
            self.fail_job(job_id, "Reserved staging name").await;
            return;
        }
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

        if let Err(e) = archive::reset(&temp_path).await {
            self.pause_storage(job_id, &e.to_string()).await;
            return;
        }
        let downloaded_bytes = Arc::new(AtomicU64::new(saved_bytes));

        // Progress reporter
        let progress_jobs = self.jobs.clone();
        let progress_db = self.db.clone();
        let network_bytes = Arc::new(AtomicU64::new(0));
        let progress_network = network_bytes.clone();
        let progress_control = self.service.control.clone();
        let progress_queue = self.service.queue.clone();
        let progress_counter = downloaded_bytes.clone();
        let progress_total = total_bytes;
        let checks = Arc::new(Checks::default());
        let current_checks = checks.clone();
        let progress_handle = tokio::spawn(async move {
            let verification = Processing::new();
            let mut db_tick = 0u32;
            let mut last_bytes = 0u64;
            // EWMA-smoothed speed so the UI number doesn't jitter every tick
            // (SABnzbd bpsmeter); resets to 0 while parked since bytes stall.
            let mut speed_ewma = 0.0f64;
            let mut last_sample = tokio::time::Instant::now();
            loop {
                tokio::time::sleep(Duration::from_millis(500)).await;
                let bytes = progress_counter.load(Ordering::Relaxed);
                let progress = percent(bytes);
                let received = progress_network.load(Ordering::Relaxed);
                let now = tokio::time::Instant::now();
                let elapsed = now.duration_since(last_sample).as_secs_f64().max(0.001);
                last_sample = now;
                let receiving = received > last_bytes;
                let instant = received.saturating_sub(last_bytes) as f64 / elapsed;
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
                    // A concurrent transfer takes priority over a local CRC pass.
                    let checking = current_checks.progress(check_total).filter(|_| !receiving);
                    verification.report_check(&mut job.processing, checking);
                    if progress_control.is_paused()
                        || job.status == JobStatus::Paused
                        || progress_queue.is_preempted(job_id)
                        || job
                            .processing
                            .as_ref()
                            .is_some_and(|p| !matches!(p.snapshot(), Phase::Recovering { .. }))
                    {
                        speed_ewma = 0.0;
                    }
                    job.downloaded_bytes = bytes;
                    job.progress = progress;
                    job.speed_bps = speed_ewma as u64;
                } else { break; }
                drop(jobs);
                db_tick += 1;
                if db_tick.is_multiple_of(10) {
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

        // A JoinSet aborts the reader on every early return. The reader only
        // ever writes into private staging, leaving PAR2 and resume inputs intact.
        let processing = Processing::new();
        let mut direct = tokio::task::JoinSet::new();
        let (rar_done_tx, mut receiver) = tokio::sync::mpsc::channel::<PathBuf>(1);
        if self.config.download.direct_unpack && essential_files.iter().any(|f| archive::first_rar(&f.filename)) {
            let password = nzb_password.clone();
            let progress = processing.clone();
            let reader = self.postprocessing.reader.clone();
            direct.spawn(async move {
                if let Some(first) = receiver.recv().await {
                    let Ok(_reader) = reader.try_lock() else {
                        return false;
                    };
                    return archive::extract(&first, password.as_deref(), output, None, &progress)
                        .await
                        .is_ok();
                }
                false
            });
        } else {
            drop(receiver);
        }

        let articles = Arc::new(Articles {
            worker: self.clone(),
            job: job_id,
            received: network_bytes,
            verified: downloaded_bytes.clone(),
            parts,
            date: publish_date,
            _lease: lease,
        });
        // The socket pool and byte budget are shared across every file.
        // This separate limit bounds the number of open output files.
        const MAX_OPEN_FILES: usize = 64;
        let file_count = essential_files.iter()
            .filter(|file| file.segments.len() > 1)
            .count()
            .clamp(1, MAX_OPEN_FILES);
        let file_semaphore = Arc::new(tokio::sync::Semaphore::new(MAX_OPEN_FILES));
        let mut file_handles = tokio::task::JoinSet::new();

        for file in &essential_files {
            let source = articles.clone();
            let written = downloaded_bytes.clone();
            let checks = checks.clone();
            let db = self.db.clone();
            let failed_counter = total_failed.clone();
            let missing_counter = perm_missing.clone();
            let file_path = temp_path.join(&file.filename);
            let saved = checkpoints.remove(&file.filename);
            let file = Arc::new((*file).clone());
            let jobs = self.jobs.clone();
            let jid = job_id;
            let rar_tx = archive::first_rar(&file.filename).then(|| rar_done_tx.clone());
            let pipeline_depth = self.config.nntp.pipeline_requests;
            let file_permit = file_semaphore.clone();
            let control = self.service.control.clone();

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

                let segment_count = file.segments.len();
                let mut prefix = loop_restore(saved, &file_path, segment_count, &written, &checks).await?;
                let mut reader = Reader::new(source, file, prefix.segments, file_count);
                let mut file_failed = 0usize;
                // Keep the existing checkpoint interval even when a pipeline
                // is split into smaller batches to fit the cache.
                let interval = if pipeline_depth > 1 { pipeline_depth } else { 30 };
                let mut committed = prefix.segments;
                while let Some(batch) = reader.next().await? {
                    for result in batch.results {
                        match result {
                            Ok(data) => {
                                Self::write_segment(&mut prefix, &file_path, &data.bytes, &control, &jobs, jid).await?;
                                if !data.counted {
                                    written.fetch_add(data.bytes.len() as u64, Ordering::Relaxed);
                                }
                            }
                            Err(failure) => {
                                failure.account(&missing_counter, &failed_counter)?;
                                file_failed += 1;
                            }
                        }
                    }
                    if file_failed == 0 && (prefix.segments == segment_count || prefix.segments - committed >= interval) {
                        for attempt in 0.. {
                            match prefix.commit(&db, jid, &file_path).await {
                                Ok(()) => {
                                    committed = prefix.segments;
                                    break;
                                }
                                Err(e) if storage::backoff(&e, attempt).await => continue,
                                Err(e) => return Err(Self::disk_err("Checkpoint", &file_path, &e)),
                            }
                        }
                    }

                    // Fail fast on unrecoverable posts: more missing segments
                    // than PAR2 could ever repair means the upload is dead (or
                    // DMCA-removed), so stop instead of burning bandwidth on
                    // the remaining segments.
                    let failed_total = failed_counter.load(Ordering::Relaxed);
                    let unrecoverable = match par2_capacity {
                        Some(capacity) => failed_total > capacity,
                        // No usable PAR2 capacity: only a large file whose
                        // failure rate is clearly fatal triggers the abort.
                        None => segment_count >= 100 && file_failed * 4 > segment_count,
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
                        file_path.file_name().unwrap_or_default(), file_failed, segment_count);
                }

                if prefix.bytes==0 {return Ok(());}
                drop(prefix);

                info!("Written file: {}", file_path.display());

                // Notify Direct Unpack that this RAR volume is ready
                if let Some(tx) = rar_tx {
                    let _ = tx.try_send(file_path);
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
                direct.shutdown().await;
            }
            match outcome {
                Ok(Ok(())) => {}
                Ok(Err(e)) => {
                    if e == "Cancelled" { progress_handle.abort(); return; }
                    progress_handle.abort();
                    if e == PROVIDER_UNAVAILABLE {
                        self.defer_job(job_id, Some(PROVIDER_UNAVAILABLE)).await;
                        return;
                    }
                    if e.starts_with("DISKFULL:") || e.starts_with("STORAGE:") {
                        self.pause_storage(job_id, &e).await;
                        return;
                    }
                    self.fail_job(job_id, &e).await;
                    return;
                }
                Err(e) => {
                    progress_handle.abort();
                    self.fail_job_infra(job_id, &format!("File task panicked: {}", e)).await;
                    return;
                }
            }
        }

        let total_failed_segments = total_failed.load(Ordering::Relaxed);
        let permanently_missing = perm_missing.load(Ordering::Relaxed);

        // --- PAR2: only verify/repair if there were failed segments ---
        // When all CRC32 checks passed, skip PAR2 (like SABnzbd's quick-check)
        if total_failed_segments > 0 {
            direct.shutdown().await;
        }
        // The transfer counters remain usable as download checkpoints. The
        // live phase has its own denominator (e.g. uncompressed bytes).
        if let Some(job) = self.jobs.write().await.get_mut(&job_id) {
            if job.status == JobStatus::Cancelled {
                processing.interrupt();
            } else {
                job.processing = Some(processing.clone());
            }
            job.speed_bps = 0;
        }
        let repair = if total_failed_segments > 0 && has_par2_files {
            info!(
                "Job {} had {} failed segments ({} missing), running PAR2",
                job_id, total_failed_segments, permanently_missing
            );
            self.par2_repair_with_volumes(&temp_path, &par2_volumes, &articles, &processing)
                .await
        } else {
            Ok(())
        };
        // No post-processing operation below this point may fetch articles.
        // In particular, do not pin the VPN configuration during extraction.
        drop(articles);
        progress_handle.abort();
        let _ = progress_handle.await;
        if let Some(job) = self.jobs.write().await.get_mut(&job_id) {
            job.speed_bps = 0;
            job.downloaded_bytes = downloaded_bytes.load(Ordering::Relaxed);
            job.progress = percent(job.downloaded_bytes);
            if let Err(e) = self.db.update_job_progress(
                &job_id,
                job.progress,
                job.downloaded_bytes,
                total_bytes,
                0,
            ) {
                error!("Failed to persist transfer checkpoint: {e}");
                self.service.control.set_paused(true);
            }
        }
        if total_failed_segments > 0 && has_par2_files {
            if let Err(e) = repair {
                if e == "Cancelled" { return; }
                if e == PROVIDER_UNAVAILABLE {
                    self.defer_job(job_id, Some(PROVIDER_UNAVAILABLE)).await;
                    return;
                }
                if e.starts_with("DISKFULL:") || e.starts_with("STORAGE:") {
                    self.pause_storage(job_id, &e).await;
                    return;
                }
                // "post incomplete…" already says what is wrong; wrapping it in
                // "PAR2 repair failed" made a dead upload look like a repair bug.
                let msg = if e.starts_with("post incomplete") {
                    e
                } else {
                    format!("PAR2 repair failed: {}", e)
                };
                self.fail_job(job_id, &msg).await;
                return;
            }
            info!("Job {} PAR2 stage complete", job_id);
        } else if total_failed_segments > 0 && !has_par2_files {
            let total_segments = nzb.total_segments();
            self.fail_job(job_id, &format!("{total_failed_segments}/{total_segments} segments failed without recovery data")).await;
            return;
        } else if total_failed_segments == 0 {
            info!("Job {} all CRC32 checks passed — skipping PAR2 verify", job_id);
        }

        let staged = self
            .stage_files(processing::Stage {
                slot,
                directory: &temp_path,
                destination: &dest_path,
                password: nzb_password.as_deref(),
                split: split.as_ref(),
                space: &mut space,
                output,
                direct: &mut direct,
                progress: &processing,
            })
            .await;
        let Some((finishing, prepared)) = staged else {
            direct.shutdown().await;
            let _ = archive::reset(&temp_path).await;
            drop(space);
            self.defer_job(job_id, None).await;
            return;
        };
        let published = match prepared {
            Ok(true) => archive::publish(&temp_path).await.map(|()| true),
            other => other,
        };
        match published {
            Ok(true) => Self::cleanup_archives(&temp_path, split.as_ref()).await,
            Ok(false) => {}
            Err(e) if storage::transient(&e) || e.kind() == std::io::ErrorKind::StorageFull => {
                self.pause_storage(job_id, &e.to_string()).await;
                return;
            }
            Err(e) => {
                self.fail_job(job_id, &format!("Archive extraction failed: {e}")).await;
                return;
            }
        }

        // Deobfuscate any media files with random-looking names
        Self::deobfuscate_files(&temp_path, &job_name).await;

        // Move completed files from temp to destination
        let final_files = match super::completed::move_completed(&temp_path, &dest_path).await {
            Ok(files) => files,
            Err(e) if e.kind() == std::io::ErrorKind::InvalidData => {
                self.fail_job(job_id, &e.to_string()).await;
                return;
            }
            Err(e) => {
                self.pause_storage(job_id, &format!("Failed to move completed files: {}", e))
                    .await;
                return;
            }
        };

        drop(space);
        drop(finishing);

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
                    self.service.control.set_paused(true);
                    return;
                }
                job.speed_bps = 0;
                job.status = JobStatus::Completed;
                job.processing = None;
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

        let (files, archive) = archive::import_files(&nzb, final_files, &dest_path).await;
        self.webhook_client.send(&WebhookPayload {
            id: job_id,
            status: WebhookEvent::JobCompleted.status_str(),
            name, category,
            destination: destination.clone(),
            path: destination.or_else(|| Some(dest_dir.clone())),
            error: None,
            retriable: false,
            timestamp: Utc::now(),
            archive,
            files,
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

    async fn cleanup_archives(dir: &Path, split: Option<&archive::Split7z<'_>>) {
        let Ok(mut read_dir) = tokio::fs::read_dir(dir).await else { return };
        while let Ok(Some(entry)) = read_dir.next_entry().await {
            let lower = entry.file_name().to_string_lossy().to_lowercase();
            let remove = split.is_some_and(|set| set.contains(&entry.file_name().to_string_lossy()))
                || lower.ends_with(".rar")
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
    async fn par2_run(dir: &Path, processing: &Processing) -> Result<Par2Outcome, String> {
        use std::process::Stdio;
        processing.set(Phase::Verifying { progress: None });
        let par2_file = Self::find_base_par2(dir).await.ok_or_else(|| {
            "post incomplete: PAR2 index file missing (upload damaged or taken down)"
                .to_string()
        })?;
        info!("Running par2repair with: {}", par2_file.display());
        let mut child = tokio::process::Command::new("par2repair")
            .arg(&par2_file)
            .current_dir(dir)
            .env("LC_ALL", "C")
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .spawn()
            .map_err(|e| format!("Failed to execute par2repair: {e}"))?;
        let stdout = child.stdout.take().ok_or("Missing par2repair output")?;
        let report = Report::read(stdout, processing)
            .await
            .map_err(|e| format!("Cannot read par2repair output: {e}"))?;
        let status = child
            .wait()
            .await
            .map_err(|e| format!("Cannot wait for par2repair: {e}"))?;
        let outcome = report.outcome(status.success());
        if outcome == Par2Outcome::Failed {
            error!("par2repair failed (exit {:?})", status.code());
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
        articles: &Arc<Articles>,
        processing: &Processing,
    ) -> Result<(), String> {
        // Volumes still available to fetch, fewest recovery blocks first so we
        // pull the least recovery data needed to cover the deficit.
        let mut remaining: Vec<&crate::models::nzb::NzbFile> = par2_volumes.to_vec();
        remaining.sort_by_key(|f| recovery_blocks_in_volume(&f.filename).unwrap_or(u32::MAX));

        const MAX_ROUNDS: usize = 8;
        for round in 0..MAX_ROUNDS {
            let result = tokio::select! {
                _ = processing.interrupted() => return Err("Cancelled".into()),
                result = Self::par2_run(temp_path, processing) => result?,
            };
            match result {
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
                    processing.set(Phase::Recovering { progress: 0.0 });
                    let mut acquired = 0u32;
                    let mut fetched_any = false;
                    while acquired < needed && !remaining.is_empty() {
                        let vol = remaining.remove(0);
                        let blocks = recovery_blocks_in_volume(&vol.filename).unwrap_or(0);
                        if self.download_recovery_volume(vol, temp_path, articles).await? {
                            acquired = acquired.saturating_add(blocks);
                            processing.set(Phase::Recovering {
                                progress: 100.0 * f64::from(acquired.min(needed))
                                    / f64::from(needed),
                            });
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

    /// Reuse the ordered reader for recovery. The direct unpack task is
    /// already stopped and its private stage is reset on retry or restart.
    /// Only publish a complete volume to par2repair.
    async fn download_recovery_volume(
        &self,
        file: &crate::models::nzb::NzbFile,
        dir: &Path,
        articles: &Arc<Articles>,
    ) -> Result<bool, String> {
        let stage = dir.join(archive::STAGE);
        archive::reset(dir).await.map_err(|e| Self::disk_err("Reset", &stage, &e))?;
        tokio::fs::create_dir(&stage).await.map_err(|e| Self::disk_err("Create", &stage, &e))?;
        let path = stage.join("recovery");
        let mut prefix = Prefix::default();
        let mut reader = Reader::new(articles.clone(), Arc::new(file.clone()), 0, 1);
        while let Some(batch) = reader.next().await? {
            for result in batch.results {
                let data = match result {
                    Ok(data) => data,
                    Err(SegmentFailure::Unavailable) => return Err(PROVIDER_UNAVAILABLE.into()),
                    Err(_) => return Ok(false),
                };
                Self::write_segment(&mut prefix, &path, &data.bytes, &self.service.control, &self.jobs, articles.job).await?;
            }
        }
        if prefix.bytes == 0 { return Ok(false); }
        drop(prefix);
        tokio::fs::rename(&path, dir.join(&file.filename)).await
            .map_err(|e| Self::disk_err("Publish recovery volume", &path, &e))?;
        Ok(true)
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
                // Preserve the stem for the signed receipt. A URL-derived
                // job name is not evidence that the file belongs to this title.
                if !archive::opaque_video(&name) && Self::is_obfuscated(&name) {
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
        if let Err(err) = self.service.control.persist_pause(true) {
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
    async fn fail_job(&self, job_id: Uuid, error_msg: &str) {
        self.fail_job_classified(job_id, error_msg, false).await;
    }

    /// Fail a job caused by INFRASTRUCTURE / local IO (disk full, write error,
    /// unwritable mount, bad destination, dropped queue). Marks the failure
    /// retriable so the backend does NOT blacklist the release.
    async fn fail_job_infra(&self, job_id: Uuid, error_msg: &str) {
        self.fail_job_classified(job_id, error_msg, true).await;
    }

    async fn fail_job_classified(
        &self, job_id: Uuid, error_msg: &str, retriable: bool,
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
                    self.service.control.set_paused(true);
                    return;
                }
                job.speed_bps = 0;
                job.status = JobStatus::Failed;
                job.error = Some(error_msg.to_string());
                job.completed_at = Some(completed_at);
                (job.name.clone(), job.category.clone(), job.destination.clone())
            } else { return; }
        };

        self.webhook_client.send(&WebhookPayload {
            id: job_id,
            status: WebhookEvent::JobFailed.status_str(),
            name, category,
            destination: destination.clone(), path: destination,
            error: Some(error_msg.to_string()),
            retriable,
            timestamp: Utc::now(),
            files: Vec::new(),
            archive: None,
        }).await;

        // A display name or final destination may refer to another job's
        // completed files. Only this generated scratch directory belongs to us.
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

    #[tokio::test]
    async fn restore_credits_verified_data_once_and_deducts_only_invalid_files() {
        let dir = std::env::temp_dir().join(Uuid::new_v4().to_string());
        std::fs::create_dir(&dir).unwrap();
        let data = b"good";
        let saved = Some(SavedPrefix {
            segments: 1,
            bytes: data.len() as u64,
            crc: crc32fast::hash(data),
        });
        let written = AtomicU64::new(4 * 4);
        let checks = Checks::default();
        for (i, contents) in [Some(&data[..]), Some(&b"bad!"[..]), None, Some(&b"g"[..])]
            .into_iter()
            .enumerate()
        {
            let path = dir.join(i.to_string());
            if let Some(contents) = contents {
                std::fs::write(&path, contents).unwrap();
            }
            let p = loop_restore(saved, &path, 3, &written, &checks)
                .await
                .unwrap();
            assert_eq!(p.segments, usize::from(i == 0));
            assert_eq!(written.load(Ordering::Relaxed), 16 - i as u64 * 4);
        }
        let fresh = loop_restore(None, &dir.join("new"), 1, &written, &checks)
            .await
            .unwrap();
        assert_eq!(fresh.segments, 0);
        assert_eq!(written.load(Ordering::Relaxed), 4);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn directory_creation_distinguishes_capacity_from_permissions() {
        for code in [28, 122, 13] {
            let error = std::io::Error::from_raw_os_error(code);
            let reason = DownloadWorker::disk_err("Create directory", Path::new("tmp"), &error);
            assert_eq!(reason.starts_with("DISKFULL:"), code != 13);
        }
    }
}
