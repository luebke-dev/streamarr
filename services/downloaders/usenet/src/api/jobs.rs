use crate::api::AppState;
use crate::error::AppError;
use crate::models::job::{CreateJobRequest, Job, JobResponse, JobStatus, QueueEntry};
use axum::extract::{Path, State};
use axum::http::StatusCode;
use axum::Json;
use base64::Engine;
use chrono::Utc;
use serde::{Deserialize, Serialize};
use streamarr_downloader_common::queue::PLAY_NOW;
use uuid::Uuid;

pub async fn create_job(
    State(state): State<AppState>,
    Json(request): Json<CreateJobRequest>,
) -> Result<(StatusCode, Json<JobResponse>), AppError> {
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
        state
            .http_client
            .get(url)
            .send()
            .await
            .map_err(|e| AppError::InvalidNzb(format!("Failed to fetch NZB URL: {}", e)))?
            .text()
            .await
            .map_err(|e| AppError::InvalidNzb(format!("Failed to read NZB response: {}", e)))?
    } else {
        return Err(AppError::InvalidNzb(
            "Either nzb_url or nzb_content must be provided".to_string(),
        ));
    };

    let job = Job::new(request, nzb_content);
    let response = JobResponse::from(&job);
    let entry = QueueEntry {
        job_id: job.id,
        priority: job.priority,
        created_at: job.created_at,
    };

    // Persist to DB
    if state
        .db
        .insert_job(&job)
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

fn response(state: &AppState, job: &Job) -> JobResponse {
    let mut row = JobResponse::from(job);
    if job.status == JobStatus::Downloading && state.queue.is_preempted(job.id) {
        row.status = JobStatus::Queued;
        row.speed_bps = 0;
    }
    row
}

pub async fn list_jobs(State(state): State<AppState>) -> Json<Vec<JobResponse>> {
    // Read from DB for complete history (includes completed/failed from previous runs)
    match state.db.get_all_jobs() {
        Ok(db_jobs) => {
            // Merge with in-memory state for live progress of active jobs
            let mem_jobs = state.jobs.read().await;
            let mut responses: Vec<JobResponse> = db_jobs
                .iter()
                .map(|db_job| {
                    if let Some(mem_job) = mem_jobs.get(&db_job.id) {
                        response(&state, mem_job)
                    } else {
                        JobResponse::from(db_job)
                    }
                })
                .collect();
            responses.sort_by(|a, b| b.created_at.cmp(&a.created_at));
            Json(responses)
        }
        Err(_) => {
            // Fallback to memory
            let jobs = state.jobs.read().await;
            let mut responses: Vec<JobResponse> =
                jobs.values().map(|job| response(&state, job)).collect();
            responses.sort_by(|a, b| b.created_at.cmp(&a.created_at));
            Json(responses)
        }
    }
}

pub async fn get_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<JobResponse>, AppError> {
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
        .map(|job| Json(JobResponse::from(&job)))
        .ok_or_else(|| AppError::JobNotFound(id.to_string()))
}

/// Promote the original job, even if it is already transferring. Never
/// unpause, recreate, or enqueue a second copy of an in-flight job.
pub async fn promote_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<JobResponse>, AppError> {
    let mut jobs = state.jobs.write().await;
    let Some(job) = jobs.get_mut(&id) else {
        drop(jobs);
        return get_job(State(state), Path(id)).await;
    };
    if job.priority < PLAY_NOW && matches!(job.status, JobStatus::Downloading | JobStatus::Queued) {
        state
            .db
            .promote(&id)
            .map_err(|e| AppError::Download(e.to_string()))?;
        job.priority = PLAY_NOW;
        state.queue.promote(id);
    }
    Ok(Json(response(&state, job)))
}

/// A running job releases its resources at the next checkpoint. A queued
/// job is removed from the scheduler immediately.
pub async fn pause_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<JobResponse>, AppError> {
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
        job.started_at = started;
        job.speed_bps = 0;
        state.queue.set_paused(id, true);
    }
    Ok(Json(response(&state, job)))
}

/// Serialize both paths so concurrent requests cannot enqueue a restored job twice.
pub async fn resume_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<JobResponse>, AppError> {
    let mut jobs = state.jobs.write().await;
    let parked = jobs.get(&id).is_some_and(|job| job.started_at.is_some());
    let job = match jobs.entry(id) {
        std::collections::hash_map::Entry::Occupied(e) => e.into_mut(),
        std::collections::hash_map::Entry::Vacant(e) => {
            let item = state
                .db
                .get_job(&id)
                .map_err(|e| AppError::Download(e.to_string()))?
                .ok_or_else(|| AppError::JobNotFound(id.to_string()))?;
            if item.status != JobStatus::Paused {
                return Ok(Json(JobResponse::from(&item)));
            }
            e.insert(item)
        }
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

#[derive(Serialize)]
pub struct ControlResponse {
    pub paused: bool,
    pub speed_limit_kbps: u64,
}

pub async fn get_control(State(state): State<AppState>) -> Json<ControlResponse> {
    Json(ControlResponse {
        paused: state.control.is_paused(),
        speed_limit_kbps: state.control.speed_limit_kbps(),
    })
}

pub async fn pause_all(State(state): State<AppState>) -> Result<Json<ControlResponse>, AppError> {
    state
        .control
        .persist_pause(&state.db, true)
        .map_err(|e| AppError::Download(e.to_string()))?;
    Ok(Json(ControlResponse {
        paused: true,
        speed_limit_kbps: state.control.speed_limit_kbps(),
    }))
}

pub async fn resume_all(State(state): State<AppState>) -> Result<Json<ControlResponse>, AppError> {
    state
        .control
        .persist_pause(&state.db, false)
        .map_err(|e| AppError::Download(e.to_string()))?;
    Ok(Json(ControlResponse {
        paused: false,
        speed_limit_kbps: state.control.speed_limit_kbps(),
    }))
}

#[derive(Deserialize)]
pub struct SpeedLimitRequest {
    pub kbps: u64,
}

pub async fn set_speed_limit(
    State(state): State<AppState>,
    Json(req): Json<SpeedLimitRequest>,
) -> Json<ControlResponse> {
    state.control.set_speed_limit_kbps(req.kbps);
    Json(ControlResponse {
        paused: state.control.is_paused(),
        speed_limit_kbps: state.control.speed_limit_kbps(),
    })
}

pub async fn cancel_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<JobResponse>, AppError> {
    let mut jobs = state.jobs.write().await;
    let job = jobs
        .get_mut(&id)
        .ok_or_else(|| AppError::JobNotFound(id.to_string()))?;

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
            job.speed_bps = 0;
            state.queue.remove(&id);
            Ok(Json(response(&state, job)))
        }
        _ => Ok(Json(response(&state, job))),
    }
}
