use crate::{
    jobs::{self, Job, Selection},
    provider::{self, Failure, Source},
    Service,
};
use axum::{
    extract::{Path, Query, State},
    http::StatusCode as Code,
    routing::{get, post},
    Json, Router,
};
use serde::Deserialize;
use serde_json::{json, Value};
use streamarr_downloader_common::{
    auth::ServiceAuth,
    database::{self, JobFilter},
    queue::Promotion,
    status,
};
use uuid::Uuid;

pub fn router(svc: Service, auth: &ServiceAuth) -> Router {
    let controls = status::routes(svc.control.clone(), svc.queue.clone(), svc.network.clone());
    let net = svc.network.private_routes();
    let api = Router::new()
        .route("/api/search", post(search))
        .route("/api/inspect", post(inspect))
        .route("/api/jobs", get(list).post(create))
        .route("/api/jobs/{id}", get(details).delete(cancel))
        .route("/api/jobs/{id}/pause", post(pause))
        .route("/api/jobs/{id}/resume", post(resume))
        .route("/api/jobs/{id}/promote", post(promote))
        .with_state(svc);
    auth.protect(api.merge(net).merge(controls)).route(
        "/api/health",
        get(|| async { Json(json!({"status":"ok"})) }),
    )
}

type Reply = Result<Json<Job>, Code>;
const BUSY: Code = Code::SERVICE_UNAVAILABLE;

fn stored<T>(value: rusqlite::Result<T>) -> Result<T, Code> {
    value.map_err(|_| BUSY)
}
fn job(db: &rusqlite::Connection, id: Uuid) -> Result<Job, Code> {
    stored(jobs::get(db, id))?.ok_or(Code::NOT_FOUND)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Search {
    query: String,
}

async fn search(State(s): State<Service>, Json(body): Json<Search>) -> Result<Json<Value>, Code> {
    if body.query.trim().is_empty()
        || body.query.chars().count() > 250
        || body.query.chars().any(char::is_control)
    {
        return Err(Code::BAD_REQUEST);
    }
    let _slot = metadata_slot(&s).await?;
    let lease = s.network.acquire().await;
    let hits = provider::search(&body.query, &lease)
        .await
        .map_err(|error| network_error(&s, error))?;
    Ok(Json(json!({"items":hits})))
}

async fn metadata_slot(s: &Service) -> Result<tokio::sync::SemaphorePermit<'_>, Code> {
    if s.control.is_paused() || stored(crate::worker::cooling(s))? {
        return Err(Code::TOO_MANY_REQUESTS);
    }
    let permit = tokio::time::timeout(std::time::Duration::from_secs(3), s.capacity.acquire())
        .await
        .map_err(|_| Code::TOO_MANY_REQUESTS)?
        .map_err(|_| BUSY)?;
    if s.control.is_paused() || stored(crate::worker::cooling(s))? {
        return Err(Code::TOO_MANY_REQUESTS);
    }
    Ok(permit)
}

fn network_error(s: &Service, error: Failure) -> Code {
    match error {
        Failure::Unsupported | Failure::Changed => Code::UNPROCESSABLE_ENTITY,
        Failure::Retry(delay) => {
            let _ = crate::worker::cooldown(s, delay);
            BUSY
        }
        _ => BUSY,
    }
}

async fn inspect(
    State(s): State<Service>,
    Json(source): Json<Source>,
) -> Result<Json<Value>, Code> {
    if !source.valid() {
        return Err(Code::BAD_REQUEST);
    }
    let _slot = metadata_slot(&s).await?;
    let lease = s.network.acquire().await;
    let candidate = provider::inspect(&source, &lease)
        .await
        .map_err(|err| network_error(&s, err))?;
    Ok(Json(
        json!({"metadata":candidate.metadata,"fingerprint":candidate.metadata.fingerprint()}),
    ))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewJob {
    job_id: Uuid,
    selection: Selection,
    priority: u8,
}

async fn create(State(s): State<Service>, Json(req): Json<NewJob>) -> Reply {
    if !(1..=10).contains(&req.priority) || !req.selection.valid() || req.job_id.is_nil() {
        return Err(Code::UNPROCESSABLE_ENTITY);
    }
    let db = stored(database::lock(&s.db))?;
    let created = stored(jobs::create(&db, req.job_id, &req.selection, req.priority))?;
    let existing = job(&db, req.job_id)?;
    if existing.selection != req.selection {
        return Err(Code::CONFLICT);
    }
    if created {
        s.queue.push(existing.entry());
    }
    Ok(Json(existing))
}

async fn details(State(s): State<Service>, Path(id): Path<Uuid>) -> Reply {
    let db = stored(database::lock(&s.db))?;
    Ok(Json(job(&db, id)?))
}

async fn list(
    State(s): State<Service>,
    Query(filter): Query<JobFilter>,
) -> Result<Json<Vec<Job>>, Code> {
    let db = stored(database::lock(&s.db))?;
    Ok(Json(stored(jobs::list(&db, filter))?))
}

async fn promote(
    State(s): State<Service>,
    Path(id): Path<Uuid>,
    Query(p): Query<Promotion>,
) -> Reply {
    let db = stored(database::lock(&s.db))?;
    let priority = database::promote(&db, id, p.priority as u8).map_err(|_| Code::CONFLICT)?;
    s.queue.promote(id, priority);
    Ok(Json(job(&db, id)?))
}

async fn cancel(State(s): State<Service>, Path(id): Path<Uuid>) -> Reply {
    change(s, id, "cancelled")
}
async fn pause(State(s): State<Service>, Path(id): Path<Uuid>) -> Reply {
    change(s, id, "paused")
}
async fn resume(State(s): State<Service>, Path(id): Path<Uuid>) -> Reply {
    change(s, id, "queued")
}

fn change(s: Service, id: Uuid, next: &str) -> Reply {
    let db = stored(database::lock(&s.db))?;
    let current = job(&db, id)?;
    if current.status == next {
        return Ok(Json(current));
    }
    if !matches!(
        (current.status.as_str(), next),
        ("paused", "queued")
            | ("queued" | "downloading", "paused")
            | ("queued" | "paused" | "downloading", "cancelled")
    ) {
        return Err(Code::CONFLICT);
    }
    stored(jobs::state(&db, id, next, None))?;
    s.queue.remove(&id);
    s.queue.set_paused(id, next != "queued");
    if next == "queued" {
        s.queue.push(current.entry());
    }
    Ok(Json(job(&db, id)?))
}
