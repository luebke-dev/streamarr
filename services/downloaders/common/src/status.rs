//! Private administrative routes shared by all downloader processes.
//! The HTTP layer is always mounted behind ServiceAuth, never on /api/health.
use crate::{
    control::DownloadControl,
    database,
    queue::PriorityQueue,
    service::Downloader,
    vpn::{Resources, Status},
};
use axum::{
    extract::{Query, State},
    http::StatusCode,
    routing::{get, post},
    Json, Router,
};
use serde::{Deserialize, Serialize};
use std::{collections::HashMap, sync::Arc};
use uuid::Uuid;

#[derive(Default, Debug, Serialize, PartialEq, Eq)]
struct Counts {
    queued: u64,
    active: u64,
    paused: u64,
    seeding: u64,
    completed: u64,
    failed: u64,
    cancelled: u64,
}

#[derive(Serialize)]
struct Control {
    paused: bool,
    speed_limit_kbps: u64,
}

#[derive(Serialize)]
struct Overview {
    #[serde(flatten)]
    control: Control,
    counts: Counts,
    connections: usize,
    wireguard: Status,
}

impl DownloadControl {
    fn snapshot(&self) -> Control {
        Control {
            paused: self.is_paused(),
            speed_limit_kbps: self.speed_limit_kbps(),
        }
    }

    /// The covering index serves history counts. Only in-flight jobs need
    /// individual IDs to account for transfers parked by play-on-demand.
    fn counts(&self, queue: &PriorityQueue, paused: bool) -> rusqlite::Result<Counts> {
        let db = database::lock(&self.db)?;
        let mut counts = Counts::default();
        let mut groups=db.prepare_cached(
            "SELECT status, COUNT(*) FROM jobs WHERE status NOT IN ('downloading','seeding') GROUP BY status",
        )?;
        let mut rows = groups.query([])?;
        while let Some(row) = rows.next()? {
            let count = database::counter(row, 1)?;
            match row.get_ref(0)?.as_str()? {
                "queued" => counts.queued = count,
                "paused" => counts.paused = count,
                "completed" => counts.completed = count,
                "failed" => counts.failed = count,
                "cancelled" => counts.cancelled = count,
                _ => {}
            }
        }
        let mut running = db.prepare_cached(
            "SELECT id,status FROM jobs WHERE status IN ('downloading','seeding')",
        )?;
        let mut rows = running.query([])?;
        while let Some(row) = rows.next()? {
            if paused || queue.is_preempted(database::field(row, 0)?) {
                counts.paused += 1;
            } else if row.get_ref(1)?.as_str()? == "seeding" {
                counts.seeding += 1;
            } else {
                counts.active += 1;
            }
        }
        Ok(counts)
    }
}

pub(crate) fn routes<R: Resources>(service: Arc<Downloader<R>>) -> Router {
    let router = Router::new()
        .route("/api/status/jobs", get(job_results))
        .route("/api/control", get(current))
        .route("/api/control/pause", post(|State(ctl)| change(ctl, true)))
        .route("/api/control/resume", post(|State(ctl)| change(ctl, false)))
        .route("/api/control/speedlimit", post(rate));
    let status = Router::new()
        .route("/api/status", get(overview::<R>))
        .with_state(service.clone());
    router.with_state(service.control.clone()).merge(status)
}

async fn overview<R: Resources>(
    State(service): State<Arc<Downloader<R>>>,
) -> Result<Json<Overview>, StatusCode> {
    let s = service.clone();
    let (control, counts) = tokio::task::spawn_blocking(move || {
        let control = s.control.snapshot();
        let counts = s.control.counts(&s.queue, control.paused)?;
        Ok::<_, rusqlite::Error>((control, counts))
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let lease = service.network.acquire().await;
    Ok(Json(Overview {
        control,
        counts,
        connections: lease.resources.connections(),
        wireguard: service.network.describe(&lease),
    }))
}

#[derive(Deserialize)]
struct Lookup {
    ids: String,
}

// Include only final outcomes for the requested IDs. Nothing here changes
// transfer state or exposes release names, error messages or download URLs.
async fn job_results(
    State(control): State<Arc<DownloadControl>>,
    Query(lookup): Query<Lookup>,
) -> Result<Json<HashMap<String, String>>, StatusCode> {
    let ids = lookup.ids.split(',');
    if ids.clone().take(129).count() > 128 {
        return Err(StatusCode::BAD_REQUEST);
    }
    let ids = ids
        .map(Uuid::parse_str)
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| StatusCode::BAD_REQUEST)?;
    tokio::task::spawn_blocking(move || {
        let db = database::lock(&control.db)?;
        let mut query = db.prepare_cached(
            "SELECT id, CASE WHEN status = 'failed' AND instr(error, 'segment(s) missing') > 0
                             THEN 'missing_segments' ELSE status END
             FROM jobs WHERE id IN (SELECT value FROM json_each(?1))
             AND status IN ('completed','failed','cancelled')",
        )?;
        let rows = query.query_map([serde_json::json!(ids).to_string()], |row| {
            Ok((row.get(0)?, row.get(1)?))
        })?;
        rows.collect::<rusqlite::Result<HashMap<String, String>>>()
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map(Json)
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)
}

async fn current(State(control): State<Arc<DownloadControl>>) -> Json<Control> {
    Json(control.snapshot())
}

async fn change(control: Arc<DownloadControl>, paused: bool) -> Result<Json<Control>, StatusCode> {
    tokio::task::spawn_blocking(move || {
        control
            .persist_pause(paused)
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        Ok(Json(control.snapshot()))
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}

#[derive(Deserialize)]
struct SpeedLimitRequest {
    kbps: u64,
}

async fn rate(
    State(control): State<Arc<DownloadControl>>,
    Json(req): Json<SpeedLimitRequest>,
) -> Result<Json<Control>, StatusCode> {
    tokio::task::spawn_blocking(move || {
        control.persist_rate(req.kbps).map_err(|err| match err {
            crate::control::RateError::UnsupportedRate => StatusCode::UNPROCESSABLE_ENTITY,
            crate::control::RateError::Storage(_) => StatusCode::SERVICE_UNAVAILABLE,
        })?;
        Ok(Json(control.snapshot()))
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{path::Path, sync::Mutex};

    #[tokio::test]
    async fn job_results_are_bounded_and_only_report_requested_terminal_jobs() {
        let db = database::open(Path::new(":memory:")).unwrap();
        db.execute_batch("CREATE TABLE jobs (id TEXT PRIMARY KEY, status TEXT, error TEXT);")
            .unwrap();
        let mut ids = Vec::new();
        for status in [
            "completed",
            "failed",
            "cancelled",
            "paused",
            "failed",
            "completed",
        ] {
            let id = Uuid::new_v4().to_string();
            let error = if ids.len() == 1 {
                "2 segment(s) missing, private detail"
            } else {
                "private detail"
            };
            db.execute("INSERT INTO jobs VALUES (?1,?2,?3)", [&id, status, error])
                .unwrap();
            ids.push(id);
        }
        let control = Arc::new(
            DownloadControl::open(
                Arc::new(Mutex::new(db)),
                crate::control::RatePolicy::Torrent,
            )
            .unwrap(),
        );
        let read = |ids| job_results(State(control.clone()), Query(Lookup { ids }));
        let mut requested = ids[..5].to_vec();
        requested.push(Uuid::new_v4().to_string());
        let Json(found) = read(requested.join(",")).await.unwrap();
        assert_eq!(found.len(), 4);
        assert_eq!(found[&ids[0]], "completed");
        assert_eq!(found[&ids[1]], "missing_segments");
        assert_eq!(found[&ids[2]], "cancelled");
        assert_eq!(found[&ids[4]], "failed");
        for bad in [
            "".into(),
            "wrong".into(),
            vec![ids[0].clone(); 129].join(","),
        ] {
            assert_eq!(read(bad).await.unwrap_err(), StatusCode::BAD_REQUEST);
        }
    }

    #[test]
    fn history_and_active_counts_respect_global_and_individual_pause() {
        let db = database::open(Path::new(":memory:")).unwrap();
        db.execute_batch("CREATE TABLE jobs (id TEXT, status TEXT, content BLOB);")
            .unwrap();
        for status in [
            "queued",
            "downloading",
            "paused",
            "completed",
            "seeding",
            "failed",
            "failed",
            "cancelled",
        ] {
            db.execute(
                "INSERT INTO jobs(id,status) VALUES (?1,?2)",
                [Uuid::new_v4().to_string(), status.into()],
            )
            .unwrap();
        }
        let control = DownloadControl::open(
            Arc::new(Mutex::new(db)),
            crate::control::RatePolicy::Torrent,
        )
        .unwrap();
        let queue = PriorityQueue::new();
        let mut expected = Counts {
            active: 1,
            paused: 1,
            queued: 1,
            completed: 1,
            seeding: 1,
            failed: 2,
            cancelled: 1,
        };
        assert_eq!(control.counts(&queue, false).unwrap(), expected);
        expected.paused = 3;
        expected.seeding = 0;
        expected.active = 0;
        assert_eq!(control.counts(&queue, true).unwrap(), expected);
        assert_eq!(control.counts(&queue, false).unwrap().paused, 1);
    }
}
