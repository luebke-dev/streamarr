use crate::api::AppState;
use crate::error::AppError;
use crate::models::job::{CreateJobRequest, Job, JobStatus, TorrentSource};
use crate::torrent::parser;
use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::Json;
use base64::Engine;
use streamarr_downloader_common::database::JobFilter;
use streamarr_downloader_common::queue::{JobAction, Promotion};
use uuid::Uuid;

async fn resolve_source(
    state: &AppState,
    request: &mut CreateJobRequest,
) -> Result<(parser::ParsedTorrent, TorrentSource), AppError> {
    if let Some(uri) = request.magnet_uri.take() {
        return Ok((parser::parse_magnet(&uri)?, TorrentSource::Magnet(uri)));
    }

    let (bytes, encoded) = if let Some(url) = &request.torrent_url {
        let bytes = state.service.network.fetch(url).await?;
        (bytes, None)
    } else if let Some(encoded) = request.torrent_content.take() {
        let bytes = base64::engine::general_purpose::STANDARD
            .decode(&encoded)
            .map_err(|e| AppError::InvalidTorrent(format!("Invalid base64: {e}")))?;
        (bytes, Some(encoded))
    } else {
        return Err(AppError::InvalidTorrent(
            "Either magnet_uri, torrent_url, or torrent_content must be provided".to_string(),
        ));
    };
    let parsed = parser::parse_torrent_file(&bytes)?;
    let encoded =
        encoded.unwrap_or_else(|| base64::engine::general_purpose::STANDARD.encode(bytes));
    Ok((parsed, TorrentSource::Metadata(encoded)))
}

pub async fn create_job(
    State(state): State<AppState>,
    Json(mut request): Json<CreateJobRequest>,
) -> Result<(StatusCode, Json<Job>), AppError> {
    let _submission = request
        .job_id
        .map(|id| {
            state
                .service
                .queue
                .begin_submission(id)
                .ok_or(AppError::JobConflict)
        })
        .transpose()?;
    // A previous response may have been lost. The source URL may already have expired.
    if let Some(id) = request.job_id {
        if let Some(job) = state.db.get_job(id)? {
            return Ok((StatusCode::OK, Json(response(&state, job))));
        }
    }
    let (parsed, source) = resolve_source(&state, &mut request).await?;
    let job = Job::new(request, parsed.name, Some(parsed.info_hash));
    if state.db.insert_job(&job, &source, &state.service.queue)? == 0 {
        return get_job(State(state), Path(job.id))
            .await
            .map(|job| (StatusCode::OK, job));
    }
    Ok((StatusCode::CREATED, Json(job)))
}

fn response(state: &AppState, mut job: Job) -> Job {
    if job.status == JobStatus::Downloading && state.service.queue.is_preempted(job.id) {
        job.status = JobStatus::Queued;
        job.download_speed = 0;
        job.upload_speed = 0;
    }
    job
}

fn find_job(state: &AppState, id: Uuid) -> Result<Job, AppError> {
    state
        .db
        .get_job(id)?
        .ok_or_else(|| AppError::JobNotFound(id.to_string()))
}

pub async fn list_jobs(
    State(state): State<AppState>,
    Query(filter): Query<JobFilter>,
) -> Result<Json<Vec<Job>>, AppError> {
    let jobs = state.db.list_jobs(filter)?;
    Ok(Json(
        jobs.into_iter().map(|job| response(&state, job)).collect(),
    ))
}

pub async fn get_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<Job>, AppError> {
    let job = find_job(&state, id)?;
    Ok(Json(response(&state, job)))
}

pub async fn promote_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
    Query(request): Query<Promotion>,
) -> Result<Json<Job>, AppError> {
    let job = state
        .db
        .promote(id, request.priority as u8, &state.service.queue)?;
    Ok(Json(response(&state, job)))
}

fn change(state: AppState, id: Uuid, action: JobAction) -> Result<Json<Job>, AppError> {
    let job = state.db.change(id, action, &state.service.queue)?;
    Ok(Json(response(&state, job)))
}

pub async fn pause_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<Job>, AppError> {
    change(state, id, JobAction::Pause)
}

pub async fn resume_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<Job>, AppError> {
    change(state, id, JobAction::Resume)
}

pub async fn cancel_job(
    State(state): State<AppState>,
    Path(id): Path<Uuid>,
) -> Result<Json<Job>, AppError> {
    change(state, id, JobAction::Cancel)
}
