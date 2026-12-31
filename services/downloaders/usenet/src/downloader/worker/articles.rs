//! Parallel NNTP reads with one ordered, checkpointable writer per file.
use super::{DownloadWorker, NetworkLease, SegmentFailure, PROVIDER_UNAVAILABLE};
use crate::downloader::cache::CacheReservation;
use crate::downloader::decoder::{decode_yenc, is_dmca_content};
use crate::error::AppError;
use crate::models::job::JobStatus;
use crate::models::nzb::{NzbFile, NzbSegment};
use chrono::{DateTime, Utc};
use rand::Rng;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::OwnedSemaphorePermit;
use tokio_util::task::JoinQueue;
use uuid::Uuid;

pub(super) struct Articles {
    pub worker: DownloadWorker,
    pub job: Uuid,
    pub received: Arc<AtomicU64>,
    pub verified: Arc<AtomicU64>,
    pub parts: crate::db::parts::Index,
    pub date: Option<DateTime<Utc>>,
    // Even a cancelled reader holds the VPN lease until its last task exits.
    pub _lease: NetworkLease,
}

pub(super) struct Article {
    pub bytes: Vec<u8>,
    pub counted: bool,
}

pub(super) struct Batch {
    pub results: Vec<Result<Article, SegmentFailure>>,
    _cache: CacheReservation,
    _ahead: Option<OwnedSemaphorePermit>,
}

pub(super) struct Reader {
    source: Arc<Articles>,
    file: Arc<NzbFile>,
    cursor: usize,
    depth: usize,
    pending: JoinQueue<Batch>,
}

impl Reader {
    pub fn new(source: Arc<Articles>, file: Arc<NzbFile>, skip: usize, files: usize) -> Self {
        let config = &source.worker.config;
        let share = config.usenet.connections.div_ceil(files.max(1)).max(1);
        // Keep enough independent batches for short, single-file releases too.
        let depth = config
            .nntp
            .pipeline_requests
            .min((file.segments.len() - skip) / share)
            .max(1);
        Self {
            source,
            file,
            cursor: skip,
            depth,
            pending: JoinQueue::new(),
        }
    }

    /// The front batch may wait for cache space. All lookahead is opportunistic:
    /// waiting for a later reservation could deadlock the writer holding the first.
    /// Drain already scheduled batches before yielding to a playback request.
    pub async fn next(&mut self) -> Result<Option<Batch>, String> {
        let worker = &self.source.worker;
        let job = self.source.job;
        let connections = worker.config.usenet.connections;
        let budget = worker.article_cache.batch_budget(connections);
        while self.cursor < self.file.segments.len() && self.pending.len() < connections {
            let (len, bytes) = batch_size(&self.file.segments[self.cursor..], self.depth, budget);
            let (cache, ahead) = if self.pending.is_empty() {
                if DownloadWorker::wait_for_job(
                    &worker.service.control,
                    &worker.jobs,
                    job,
                    Some(&worker.service.queue),
                )
                .await
                {
                    return Err("Cancelled".into());
                }
                (worker.article_cache.reserve(bytes).await, None)
            } else {
                // Don't read far ahead of a throttled writer.
                let rate = worker.service.control.speed_limit_kbps();
                if rate != 0
                    && (self.pending.len() as u64 + 1).saturating_mul(bytes as u64)
                        > rate.saturating_mul(1024)
                {
                    break;
                }
                let Some(slot) = worker.nntp_pool.try_read_ahead() else {
                    break;
                };
                let Some(cache) = worker.article_cache.try_reserve(bytes) else {
                    break;
                };
                (cache, Some(slot))
            };

            // Pause or preemption may have happened during the reservation.
            if worker.service.control.is_paused()
                || worker.service.queue.is_preempted(job)
                || !worker
                    .jobs
                    .read()
                    .await
                    .get(&job)
                    .is_some_and(|j| j.status == JobStatus::Downloading)
            {
                if self.pending.is_empty() {
                    continue;
                }
                break;
            }

            let source = self.source.clone();
            let file = self.file.clone();
            let start = self.cursor;
            self.cursor += len;
            self.pending.spawn(async move {
                Batch {
                    results: source.fetch(&file, start, len).await,
                    _cache: cache,
                    _ahead: ahead,
                }
            });
        }

        // JoinQueue yields in submission order and aborts all remaining tasks
        // on drop (pause, cancellation, disk error or failed provider).
        self.pending
            .join_next()
            .await
            .transpose()
            .map_err(|_| PROVIDER_UNAVAILABLE.into())
    }
}

fn batch_size(segments: &[NzbSegment], depth: usize, budget: usize) -> (usize, usize) {
    let mut total = 0usize;
    let mut len = 0;
    for segment in segments.iter().take(depth) {
        let bytes = usize::try_from(segment.bytes).unwrap_or(usize::MAX).max(1);
        if len != 0 && bytes > budget.saturating_sub(total) {
            break;
        }
        total += bytes;
        len += 1;
    }
    (len, total)
}

impl Articles {
    async fn remember(&self, file: &NzbFile, idx: usize, bytes: Vec<u8>) -> Article {
        // Single-article files already have their own immediate checkpoint.
        // PAR2 recovery volumes are disposable and must never inflate progress.
        let (bytes, counted) = if file.segments.len() > 1 && !file.is_par2_volume() {
            self.worker
                .db
                .save_part(self.job, &file.filename, idx, bytes)
                .await
        } else {
            (bytes, false)
        };
        if counted {
            self.verified
                .fetch_add(bytes.len() as u64, Ordering::Relaxed);
        }
        Article { bytes, counted }
    }

    async fn fetch(
        &self,
        file: &NzbFile,
        start: usize,
        len: usize,
    ) -> Vec<Result<Article, SegmentFailure>> {
        let segments = &file.segments[start..start + len];
        let saved = self.parts.get(&file.filename);
        let mut results = Vec::with_capacity(len);
        let mut missing = Vec::new();
        for offset in 0..len {
            let idx = start + offset;
            if let Some(size) = saved.and_then(|m| m.get(&idx)) {
                if let Some(bytes) = self
                    .worker
                    .db
                    .read_part(self.job, &file.filename, idx)
                    .await
                {
                    if bytes.len() as u64 == *size {
                        results.push(Some(Ok(Article {
                            bytes,
                            counted: true,
                        })));
                        continue;
                    }
                }
                self.verified.fetch_sub(*size, Ordering::Relaxed);
            }
            results.push(None);
            missing.push(offset);
        }

        // Save each complete BODY before awaiting the next reply. A short
        // read drops the socket, but keeps previous successes in this batch.
        let pool = &self.worker.nntp_pool;
        if missing.len() > 1 {
            let ids = missing
                .iter()
                .map(|&i| segments[i].message_id.as_str())
                .collect();
            if let Ok(mut replies) = pool.pipeline(ids, &file.groups, self.date).await {
                for &offset in &missing {
                    let Some(response) = replies.next(Some(&self.received)).await else {
                        break;
                    };
                    let Ok(body) = response else {
                        continue;
                    };
                    if is_dmca_content(&body) {
                        results[offset] = Some(Err(SegmentFailure::Missing(format!(
                            "Takedown for segment {}",
                            segments[offset].number
                        ))));
                    } else if let Ok(decoded) = decode_yenc(&body) {
                        if decoded.crc_valid {
                            results[offset] =
                                Some(Ok(self.remember(file, start + offset, decoded.data).await));
                        }
                    }
                }
            }
        }

        // Release the pipeline before single-article retries need a socket.
        let mut ordered = Vec::with_capacity(len);
        for (offset, result) in results.into_iter().enumerate() {
            ordered.push(match result {
                Some(done) => done,
                None if !pool.available() => Err(SegmentFailure::Unavailable),
                None => match self.fetch_segment(&segments[offset], &file.groups).await {
                    Ok(bytes) => Ok(self.remember(file, start + offset, bytes).await),
                    Err(error) => Err(error),
                },
            });
        }
        ordered
    }

    async fn fetch_segment(
        &self,
        seg: &NzbSegment,
        groups: &[String],
    ) -> Result<Vec<u8>, SegmentFailure> {
        let pool = &self.worker.nntp_pool;
        let seg_num = seg.number;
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

            let raw_body = match pool
                .fetch_article(&seg.message_id, groups, self.date, Some(&self.received))
                .await
            {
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
                        return Ok(result.data);
                    }
                    last_err = format!(
                        "CRC32 mismatch for segment {} (attempt {})",
                        seg_num,
                        attempt + 1
                    );
                    continue;
                }
                Err(e) => {
                    let err_str = e.to_string();
                    if err_str.contains("DMCA") || err_str.contains("takedown") {
                        is_missing = true;
                        last_err = format!("DMCA for segment {}: {}", seg_num, err_str);
                        break;
                    }
                    last_err = format!(
                        "yEnc decode error segment {} (attempt {}): {}",
                        seg_num,
                        attempt + 1,
                        e
                    );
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
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::downloader::cache::ArticleCache;

    #[test]
    fn pipelines_share_the_cache_and_always_make_progress() {
        let cache = ArticleCache::new(500 * 1024 * 1024);
        let budget = cache.batch_budget(100);
        let mut input = vec![
            NzbSegment {
                message_id: "part@test".into(),
                number: 1,
                bytes: 750 * 1024
            };
            16
        ];
        assert_eq!(batch_size(&input, 10, budget), (6, 6 * 750 * 1024));
        assert_eq!(batch_size(&input, 2, budget), (2, 2 * 750 * 1024));
        input[0].bytes = u64::MAX;
        assert_eq!(batch_size(&input, 10, budget), (1, usize::MAX));
    }

    #[tokio::test]
    async fn lookahead_yields_to_the_writer_at_capacity() {
        let cache = ArticleCache::new(1024);
        let first = cache.reserve(1024).await;
        assert!(cache.try_reserve(1).is_none());
        drop(first);
        assert!(cache.try_reserve(1024).is_some());
    }
}
