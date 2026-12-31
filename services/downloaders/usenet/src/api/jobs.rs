use crate::api::AppState;
use crate::error::AppError;
use crate::models::job::{CreateJobRequest, Job, JobStatus, QueueEntry};
use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::Json;
use base64::Engine;
use chrono::Utc;
use streamarr_downloader_common::database::JobFilter;
use streamarr_downloader_common::queue::Promotion;
use streamarr_downloader_common::vpn::DescriptorError;
use uuid::Uuid;

pub async fn create_job(
    State(state): State<AppState>,
    Json(request): Json<CreateJobRequest>,
) -> Result<(StatusCode, Json<Job>), AppError> {
    // A previous response may have been lost. The source URL may already have expired.
    if let Some(id) = request.job_id {
        if let Some(job) = state
            .db
            .get_job(&id)
            .map_err(|e| AppError::Download(format!("DB error: {e}")))?
        {
            return Ok((StatusCode::OK, Json(response(&state, &job))));
        }
    }
    if state.provider.provider().is_none() {
        return Err(AppError::Config("Configure the NNTP provider first".into()));
    }
    let nzb_content = if let Some(ref content) = request.nzb_content {
        let decoded = base64::engine::general_purpose::STANDARD
            .decode(content)
            .map_err(|e| AppError::InvalidNzb(format!("Invalid base64: {}", e)))?;
        String::from_utf8(decoded)
            .map_err(|e| AppError::InvalidNzb(format!("Invalid UTF-8 in NZB: {}", e)))?
    } else if let Some(ref url) = request.nzb_url {
        let data = state.network.fetch(url).await.map_err(|err| match err {
            DescriptorError::Invalid(reason) => AppError::InvalidNzb(reason.into()),
            DescriptorError::Unavailable => AppError::Unavailable,
        })?;
        String::from_utf8(data).map_err(|_| AppError::InvalidNzb("Invalid UTF-8 in NZB".into()))?
    } else {
        return Err(AppError::InvalidNzb(
            "Either nzb_url or nzb_content must be provided".to_string(),
        ));
    };

    let job = Job::new(request);
    let response = job.clone();
    let entry = QueueEntry {
        job_id: job.id,
        priority: job.priority,
        created_at: job.created_at,
    };

    // Persist to DB
    if state
        .db
        .insert_job(&job, &nzb_content)
        .map_err(|e| AppError::Download(format!("DB error: {}", e)))?
        == 0
    {
        return get_job(State(state), Path(job.id))
            .await
            .map(|job| (StatusCode::OK, job));
    }

    // Store in memory cache and enqueue
    {
        let mut jobs = state.jobs.write().await;
        jobs.insert(job.id, job);
    }
    state.queue.push(entry);

    Ok((StatusCode::CREATED, Json(response)))
}

fn response(state: &AppState, job: &Job) -> Job {
    let mut row = job.clone();
    if job.status == JobStatus::Downloading && state.queue.is_preempted(job.id) {
        row.status = JobStatus::Queued;
        row.speed_bps = 0;
    }
    if row.status != JobStatus::Downloading {
        row.processing = None;
    }
    row
}

pub async fn list_jobs(
    State(state): State<AppState>,
    Query(filter): Query<JobFilter>,
) -> Result<Json<Vec<Job>>, AppError> {
    // A DB error is not an empty queue. Keep the last known state in the
    // backend until the downloader can supply a complete snapshot.
    let live_only = filter.active_only;
    let mut jobs = state
        .db
        .list_jobs(filter)
        .map_err(|e| AppError::Download(e.to_string()))?;
    let current = state.jobs.read().await;
    jobs.retain_mut(|job| {
        if let Some(live) = current.get(&job.id) {
            *job = response(&state, live);
        }
        !live_only
            || matches!(
                job.status,
                JobStatus::Queued | JobStatus::Downloading | JobStatus::Paused
            )
    });
    Ok(Json(jobs))
}

pub async fn get_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<Job>, AppError> {
    // Try memory first (has live progress)
    let jobs = state.jobs.read().await;
    if let Some(job) = jobs.get(&id) {
        return Ok(Json(response(&state, job)));
    }
    drop(jobs);

    // Fallback to DB
    state
        .db
        .get_job(&id)
        .map_err(|e| AppError::Download(format!("DB error: {}", e)))?
        .map(Json)
        .ok_or_else(|| AppError::JobNotFound(id.to_string()))
}

/// Promote the original job, even if it is already transferring. Never
/// unpause, recreate, or enqueue a second copy of an in-flight job.
pub async fn promote_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
    Query(request): Query<Promotion>,
) -> Result<Json<Job>, AppError> {
    let priority = request.priority as u8;
    let mut jobs = state.jobs.write().await;
    let Some(job) = jobs.get_mut(&id) else {
        drop(jobs);
        return get_job(State(state), Path(id)).await;
    };
    if job.priority < priority && matches!(job.status, JobStatus::Downloading | JobStatus::Queued) {
        job.priority = state
            .db
            .promote(id, priority)
            .map_err(|e| AppError::Download(e.to_string()))?;
        state.queue.promote(id, job.priority);
    }
    Ok(Json(response(&state, job)))
}

/// A running job releases its resources at the next checkpoint. A queued
/// job is removed from the scheduler immediately.
pub async fn pause_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<Job>, AppError> {
    let mut jobs = state.jobs.write().await;
    let job = jobs
        .get_mut(&id)
        .ok_or_else(|| AppError::JobNotFound(id.to_string()))?;
    if matches!(job.status, JobStatus::Downloading | JobStatus::Queued) {
        let started = if job.status == JobStatus::Downloading {
            job.started_at
        } else {
            None
        };
        state
            .db
            .update_job_status(&id, &JobStatus::Paused, None, started, None)
            .map_err(|e| AppError::Download(e.to_string()))?;
        if job.status == JobStatus::Queued {
            state.queue.remove(&id);
        }
        job.status = JobStatus::Paused;
        if let Some(processing) = &job.processing {
            use crate::models::processing::Phase;
            // A partial private extraction can be discarded. Let an in-place
            // PAR2 repair reach its next safe checkpoint before pausing.
            if matches!(
                processing.snapshot(),
                Phase::Extracting { .. } | Phase::Waiting
            ) {
                processing.interrupt();
            }
        }
        job.started_at = started;
        job.speed_bps = 0;
        state.queue.set_paused(id, true);
    }
    Ok(Json(response(&state, job)))
}

/// Paused transfers are intentionally not enqueued on startup. Recover their
/// metadata on demand for both resume and cancel. A previous process's start
/// timestamp cannot represent a running worker in this process.
fn restored_job<'a>(
    state: &AppState,
    jobs: &'a mut std::collections::HashMap<Uuid, Job>,
    id: Uuid,
) -> Result<Option<&'a mut Job>, AppError> {
    let job = match jobs.entry(id) {
        std::collections::hash_map::Entry::Occupied(e) => e.into_mut(),
        std::collections::hash_map::Entry::Vacant(e) => {
            let item = state
                .db
                .get_job(&id)
                .map_err(|e| AppError::Download(e.to_string()))?
                .ok_or_else(|| AppError::JobNotFound(id.to_string()))?;
            if item.status != JobStatus::Paused {
                return Ok(None);
            }
            e.insert(item)
        }
    };
    Ok(Some(job))
}

/// Serialize both paths so concurrent requests cannot enqueue a restored job twice.
pub async fn resume_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<Job>, AppError> {
    let mut jobs = state.jobs.write().await;
    let parked = jobs.get(&id).is_some_and(|job| job.started_at.is_some());
    let Some(job) = restored_job(&state, &mut jobs, id)? else {
        drop(jobs);
        return get_job(State(state), Path(id)).await;
    };
    if job.status == JobStatus::Paused {
        let status = if parked {
            JobStatus::Downloading
        } else {
            JobStatus::Queued
        };
        let started = if parked { job.started_at } else { None };
        state
            .db
            .update_job_status(&id, &status, None, started, None)
            .map_err(|e| AppError::Download(e.to_string()))?;
        job.status = status;
        job.error = None;
        job.started_at = started;
        job.speed_bps = 0;
        state.queue.set_paused(id, false);
        if !parked {
            state.queue.push(QueueEntry {
                job_id: id,
                priority: job.priority,
                created_at: job.created_at,
            });
        }
    }
    Ok(Json(response(&state, job)))
}

pub async fn cancel_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<Job>, AppError> {
    let mut jobs = state.jobs.write().await;
    let Some(job) = restored_job(&state, &mut jobs, id)? else {
        drop(jobs);
        return get_job(State(state), Path(id)).await;
    };
    match job.status {
        JobStatus::Queued | JobStatus::Downloading | JobStatus::Paused => {
            state
                .db
                .update_job_status(
                    &id,
                    &JobStatus::Cancelled,
                    None,
                    job.started_at,
                    Some(Utc::now()),
                )
                .map_err(|e| AppError::Download(e.to_string()))?;
            job.status = JobStatus::Cancelled;
            if let Some(processing) = job.processing.take() {
                processing.interrupt();
            }
            job.speed_bps = 0;
            state.queue.remove(&id);
            Ok(Json(response(&state, job)))
        }
        _ => Ok(Json(response(&state, job))),
    }
}
