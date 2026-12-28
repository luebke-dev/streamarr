//! Durable job identity. A restart can redeliver the terminal receipt and an
//! ambiguous API timeout cannot enqueue a second copy of the same request.
use crate::provider::{Kind, Source};
use chrono::{DateTime, Utc};
use rusqlite::{params, Connection, OptionalExtension, Result};
use serde::{Deserialize, Serialize};
use std::sync::{Arc, Mutex};
use streamarr_downloader_common::{
    database::{self, JobFilter},
    queue::{PriorityQueue, QueueEntry},
};
use uuid::Uuid;

pub type Db = Arc<Mutex<Connection>>;

#[derive(Clone, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    pub source: Source,
    pub fingerprint: String,
}

impl Selection {
    pub fn valid(&self) -> bool {
        self.source.valid()
            && self.fingerprint.len() == 64
            && self
                .fingerprint
                .bytes()
                .all(|x| x.is_ascii_hexdigit() && !x.is_ascii_uppercase())
    }
}

#[derive(Serialize)]
pub struct Job {
    pub id: Uuid,
    name: String,
    pub priority: u8,
    pub created_at: DateTime<Utc>,
    pub status: String,
    pub downloaded_bytes: u64,
    pub total_bytes: u64,
    pub speed_bps: u64,
    pub progress: f64,
    pub error: Option<String>,
    #[serde(skip)]
    pub selection: Selection,
    #[serde(skip)]
    pub failures: u32,
}

impl Job {
    pub fn entry(&self) -> QueueEntry {
        QueueEntry {
            job_id: self.id,
            priority: self.priority,
            created_at: self.created_at,
        }
    }
    pub fn kind(&self) -> Kind {
        self.selection.source.kind
    }
}

const FIELDS: &str =
    "id,selection,priority,created_at,status,downloaded_bytes,total_bytes,speed_bps,error,failures";

fn row(r: &rusqlite::Row<'_>) -> Result<Job> {
    let selection: Selection =
        serde_json::from_str(r.get_ref(1)?.as_str()?).map_err(|_| rusqlite::Error::InvalidQuery)?;
    if !selection.valid() {
        return Err(rusqlite::Error::InvalidQuery);
    }
    let id = database::field(r, 0)?;
    let total_bytes = database::counter(r, 6)?;
    let downloaded_bytes = database::counter(r, 5)?;
    let status: String = r.get(4)?;
    let progress = if total_bytes == 0 {
        0.0
    } else {
        (downloaded_bytes as f64 * 100.0 / total_bytes as f64).min(100.0)
    };
    Ok(Job {
        id,
        name: format!(
            "YouTube {} · {}",
            selection.source.kind.name(),
            selection.source.source_id
        ),
        priority: r.get(2)?,
        created_at: database::field(r, 3)?,
        status,
        downloaded_bytes,
        total_bytes,
        speed_bps: database::counter(r, 7)?,
        progress,
        error: r.get(8)?,
        selection,
        failures: r.get(9)?,
    })
}

pub fn init(db: &Connection, queue: &PriorityQueue, root: &std::path::Path) -> Result<()> {
    db.execute_batch(
        "CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, selection TEXT NOT NULL, priority INTEGER NOT NULL,
        created_at TEXT NOT NULL, status TEXT NOT NULL,
        downloaded_bytes INTEGER NOT NULL DEFAULT 0, total_bytes INTEGER NOT NULL DEFAULT 0,
        speed_bps INTEGER NOT NULL DEFAULT 0, error TEXT,
        failures INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0,
        seal BLOB, acknowledged INTEGER NOT NULL DEFAULT 0
    ); CREATE TABLE IF NOT EXISTS cooldown (singleton INTEGER PRIMARY KEY, until INTEGER NOT NULL);
    CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
    CREATE INDEX IF NOT EXISTS jobs_ack ON jobs(acknowledged, status);",
    )?;
    database::index_jobs(db)?;
    // A shutdown may have happened after the final link was created and
    // before the transaction recording the completion could commit.
    let mut query = db.prepare(&format!(
        "SELECT {FIELDS},seal FROM jobs WHERE status='downloading' AND seal IS NOT NULL"
    ))?;
    let sealed = query
        .query_map([], |r| Ok((row(r)?, r.get::<_, Vec<u8>>(10)?)))?
        .collect::<Result<Vec<_>>>()?;
    drop(query);
    for (job, seal) in sealed {
        if crate::transfer::recover(root, &job, &seal) {
            state(db, job.id, "completed", None)?;
        }
    }
    for item in database::restore_queue(
        db,
        "UPDATE jobs SET status='queued',seal=NULL, speed_bps=0 WHERE status='downloading'",
    )? {
        queue.push(item);
    }
    Ok(())
}

pub fn create(db: &Connection, id: Uuid, selection: &Selection, priority: u8) -> Result<bool> {
    let data = serde_json::to_string(selection).map_err(|_| rusqlite::Error::InvalidQuery)?;
    Ok(db.execute(
        "INSERT INTO jobs(id,selection,priority,created_at,status) VALUES (?1,?2,?3,?4,'queued')
        ON CONFLICT(id) DO NOTHING",
        params![id.to_string(), data, priority, Utc::now().to_rfc3339()],
    )? == 1)
}

pub fn get(db: &Connection, id: Uuid) -> Result<Option<Job>> {
    db.query_row(
        &format!("SELECT {FIELDS} FROM jobs WHERE id=?1"),
        [id.to_string()],
        row,
    )
    .optional()
}

pub fn list(db: &Connection, filter: JobFilter) -> Result<Vec<Job>> {
    database::list_jobs(db, FIELDS, filter, row)
}

pub fn next_receipt(db: &Connection) -> Result<Option<Job>> {
    db.query_row(
        &format!(
            "SELECT {FIELDS} FROM jobs WHERE status IN ('completed','failed')
        AND acknowledged=0 ORDER BY created_at LIMIT 1"
        ),
        [],
        row,
    )
    .optional()
}

pub fn ack(db: &Connection, id: Uuid) -> Result<usize> {
    db.execute(
        "UPDATE jobs SET acknowledged=1 WHERE id=?1 AND status IN ('completed','failed')",
        [id.to_string()],
    )
}

pub fn state(db: &Connection, id: Uuid, status: &str, error: Option<&str>) -> Result<usize> {
    db.execute(
        "UPDATE jobs SET status=?2,speed_bps=0,error=?3,seal=NULL WHERE id=?1 AND
        status IN ('queued','downloading','paused')",
        params![id.to_string(), status, error],
    )
}

pub fn start(db: &Connection, id: Uuid) -> Result<bool> {
    Ok(db.execute(
        "UPDATE jobs SET status='downloading',error=NULL
        WHERE id=?1 AND status='queued'",
        [id.to_string()],
    )? == 1)
}

pub fn retry(db: &Connection, id: Uuid, when: i64) -> Result<usize> {
    db.execute(
        "UPDATE jobs SET status='queued',speed_bps=0,failures=failures+1,retry_at=?2
        WHERE id=?1 AND status='downloading'",
        params![id.to_string(), when],
    )
}

pub fn seal(db: &Connection, id: Uuid, checksum: &[u8]) -> Result<bool> {
    Ok(db.execute(
        "UPDATE jobs SET seal=?2 WHERE id=?1 AND status='downloading' AND
         total_bytes>0 AND downloaded_bytes=total_bytes",
        params![id.to_string(), checksum],
    )? == 1)
}

pub fn progress(db: &Connection, id: Uuid, done: u64, total: u64, speed: u64) -> Result<usize> {
    db.execute(
        "UPDATE jobs SET downloaded_bytes=?2,total_bytes=?3,speed_bps=?4
        WHERE id=?1 AND status='downloading'",
        params![
            id.to_string(),
            database::sql_counter(done)?,
            database::sql_counter(total)?,
            database::sql_counter(speed)?
        ],
    )
}
