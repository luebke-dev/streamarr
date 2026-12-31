//! Shared SQLite setup for downloader job stores and their durable webhook outbox.
use rusqlite::{Connection, OptionalExtension, Result};
use std::path::Path;
use std::sync::{Mutex, MutexGuard};

#[derive(Default, serde::Deserialize)]
pub struct JobFilter {
    #[serde(default)]
    pub active_only: bool,
}

// Keep the index predicate and the live query identical. History grows
// indefinitely, whereas the scheduler only needs these three states.
const ACTIVE: &str = "WHERE status IN ('queued','downloading','paused')";

pub fn index_jobs(conn: &Connection) -> Result<()> {
    conn.execute(
        &format!(
            "CREATE INDEX IF NOT EXISTS jobs_active_created ON jobs(created_at DESC) {ACTIVE}"
        ),
        [],
    )?;
    Ok(())
}

pub fn get_job<T>(
    conn: &Connection,
    columns: &'static str,
    id: uuid::Uuid,
    map: fn(&rusqlite::Row) -> Result<T>,
) -> Result<Option<T>> {
    let sql = format!("SELECT {columns} FROM jobs WHERE id=?1");
    conn.prepare_cached(&sql)?
        .query_row([id.to_string()], map)
        .optional()
}

/// Claim a queued job and read its worker state in one statement. The caller
/// holds the same SQLite lock as pause/resume. A superseded worker can never
/// take the replacement job, even if it is already back in the queue.
pub fn claim_job<T>(
    conn: &Connection,
    slot: &crate::queue::Slot,
    columns: &'static str,
    map: fn(&rusqlite::Row) -> Result<T>,
) -> Result<Option<T>> {
    if slot.state() == crate::queue::SlotState::Revoked {
        return Ok(None);
    }
    let sql = format!(
        "UPDATE jobs SET status='downloading',error=NULL
         WHERE id=?1 AND status='queued' RETURNING {columns}"
    );
    let tx = conn.unchecked_transaction()?;
    let result = tx
        .prepare_cached(&sql)?
        .query_row([slot.job_id.to_string()], map)
        .optional()?;
    tx.commit()?;
    Ok(result)
}

pub fn list_jobs<T>(
    conn: &Connection,
    columns: &'static str,
    filter: JobFilter,
    map: fn(&rusqlite::Row) -> Result<T>,
) -> Result<Vec<T>> {
    let predicate = if filter.active_only { ACTIVE } else { "" };
    let sql = format!("SELECT {columns} FROM jobs {predicate} ORDER BY created_at DESC");
    let mut statement = conn.prepare_cached(&sql)?;
    let rows = statement.query_map([], map)?;
    rows.collect()
}

pub fn open(path: &Path) -> Result<Connection> {
    if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent)
            .map_err(|err| rusqlite::Error::ToSqlConversionFailure(Box::new(err)))?;
    }
    let conn = Connection::open(path)?;
    conn.execute_batch("PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;")?;
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS pending_webhooks (
                id          TEXT PRIMARY KEY,
                url         TEXT NOT NULL,
                event_type  TEXT NOT NULL,
                payload     TEXT NOT NULL,
                job_id      TEXT NOT NULL,
                created_at  TEXT NOT NULL,
                attempts    INTEGER NOT NULL DEFAULT 0
            );",
    )?;

    Ok(conn)
}

/// Parse SQLite text using the same definitions as the downloader API.
/// Reject malformed IDs, statuses and timestamps instead of inventing new jobs.
pub fn field<T: serde::de::DeserializeOwned>(row: &rusqlite::Row, column: usize) -> Result<T> {
    let value = row.get_ref(column)?.as_str()?;
    let deserializer = serde::de::value::StrDeserializer::<serde::de::value::Error>::new(value);
    T::deserialize(deserializer).map_err(|_| {
        rusqlite::Error::FromSqlConversionFailure(
            column,
            rusqlite::types::Type::Text,
            std::io::Error::new(std::io::ErrorKind::InvalidData, "invalid job field").into(),
        )
    })
}

pub fn optional<T: serde::de::DeserializeOwned>(
    row: &rusqlite::Row,
    column: usize,
) -> Result<Option<T>> {
    match row.get_ref(column)? {
        rusqlite::types::ValueRef::Null => Ok(None),
        _ => field(row, column).map(Some),
    }
}

pub fn counter(row: &rusqlite::Row, column: usize) -> Result<u64> {
    let n: i64 = row.get(column)?;
    u64::try_from(n).map_err(|_| rusqlite::Error::IntegralValueOutOfRange(column, n))
}

pub fn sql_counter(value: u64) -> Result<i64> {
    i64::try_from(value).map_err(|e| rusqlite::Error::ToSqlConversionFailure(Box::new(e)))
}

pub fn lock(conn: &Mutex<Connection>) -> Result<MutexGuard<'_, Connection>> {
    conn.lock().map_err(|_| rusqlite::Error::InvalidQuery)
}

/// Persist the scheduling decision before waking the queue.
pub fn promote(conn: &Connection, id: uuid::Uuid, priority: u8) -> Result<u8> {
    conn.query_row(
        "UPDATE jobs SET priority=MAX(priority, ?1)
         WHERE id=?2 AND status IN ('queued','downloading') RETURNING priority",
        rusqlite::params![priority, id.to_string()],
        |row| row.get(0),
    )
}

/// Recover queue metadata before starting the API. Job payloads stay on disk
/// until a worker picks a job. Do not persist a half-restored queue on error.
pub fn restore<T>(
    conn: &Connection,
    reset: &'static str,
    columns: &'static str,
    map: fn(&rusqlite::Row) -> Result<T>,
) -> Result<Vec<T>> {
    let tx = conn.unchecked_transaction()?;
    tx.execute(reset, [])?;
    let entries = {
        let mut stmt = tx.prepare(&format!(
            "SELECT {columns} FROM jobs WHERE status = 'queued'"
        ))?;
        let rows = stmt.query_map([], map)?;
        rows.collect::<Result<Vec<_>>>()?
    };
    tx.commit()?;
    Ok(entries)
}

pub fn restore_queue(
    conn: &Connection,
    reset: &'static str,
) -> Result<Vec<crate::queue::QueueEntry>> {
    restore(conn, reset, "id, priority, created_at", |row| {
        Ok(crate::queue::QueueEntry {
            job_id: field(row, 0)?,
            priority: row.get(1)?,
            created_at: field(row, 2)?,
        })
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn live_snapshot_is_indexed_and_excludes_history() {
        let db = open(Path::new(":memory:")).unwrap();
        db.execute_batch(
            "CREATE TABLE jobs (status TEXT, created_at INTEGER);
          INSERT INTO jobs VALUES ('queued',1),('downloading',2),('paused',3),
            ('seeding',4),('failed',5),('completed',6),('cancelled',7);",
        )
        .unwrap();
        index_jobs(&db).unwrap();
        let statuses =
            |filter| list_jobs(&db, "status", filter, |r| r.get::<_, String>(0)).unwrap();
        assert_eq!(statuses(JobFilter::default()).len(), 7);
        assert_eq!(
            statuses(JobFilter { active_only: true }),
            ["paused", "downloading", "queued"]
        );
        let query =
            format!("EXPLAIN QUERY PLAN SELECT status FROM jobs {ACTIVE} ORDER BY created_at DESC");
        let plan: String = db.query_row(&query, [], |row| row.get(3)).unwrap();
        assert!(plan.contains("jobs_active_created"), "{plan}");
    }
    #[test]
    fn rejects_invalid_ids_and_dates() {
        let db = open(Path::new(":memory:")).unwrap();
        let mut stmt = db
            .prepare("SELECT 'invalid', NULL, '2026-01-02T03:04:05Z'")
            .unwrap();
        let mut rows = stmt.query([]).unwrap();
        let row = rows.next().unwrap().unwrap();
        assert!(field::<uuid::Uuid>(row, 0).is_err());
        assert!(optional::<chrono::DateTime<chrono::Utc>>(row, 0).is_err());
        assert!(optional::<chrono::DateTime<chrono::Utc>>(row, 1)
            .unwrap()
            .is_none());
        assert!(field::<chrono::DateTime<chrono::Utc>>(row, 2).is_ok());
    }
    #[test]
    fn restore_rolls_back_if_queue_data_is_invalid() {
        let db = open(Path::new(":memory:")).unwrap();
        db.execute_batch(
            "CREATE TABLE jobs (id TEXT, priority INTEGER, created_at TEXT, status TEXT);
            INSERT INTO jobs VALUES ('invalid', 3, '2026-01-02T03:04:05Z', 'downloading');",
        )
        .unwrap();
        let reset = "UPDATE jobs SET status = 'queued' WHERE status = 'downloading'";
        assert!(restore_queue(&db, reset).is_err());
        let id = uuid::Uuid::new_v4();
        assert_eq!(
            db.execute(
                "UPDATE jobs SET id = ?1 WHERE status = 'downloading'",
                [id.to_string()]
            )
            .unwrap(),
            1
        );
        assert_eq!(restore_queue(&db, reset).unwrap()[0].job_id, id);
    }
    #[test]
    fn promotion_survives_restart_without_resuming_paused_jobs() {
        let db = open(Path::new(":memory:")).unwrap();
        db.execute_batch(
            "CREATE TABLE jobs (id TEXT, priority INTEGER, created_at TEXT, status TEXT)",
        )
        .unwrap();
        for status in [
            "queued",
            "downloading",
            "paused",
            "failed",
            "cancelled",
            "completed",
        ] {
            let id = uuid::Uuid::new_v4();
            db.execute(
                "INSERT INTO jobs VALUES (?1, 5, '2026-01-02T03:04:05Z', ?2)",
                [id.to_string(), status.to_string()],
            )
            .unwrap();
            let result = promote(&db, id, crate::queue::PREFETCH);
            if matches!(status, "queued" | "downloading") {
                assert_eq!(result.unwrap(), crate::queue::PREFETCH);
                if status == "downloading" {
                    let now = crate::queue::PLAY_NOW;
                    assert_eq!(promote(&db, id, now).unwrap(), now);
                    assert_eq!(promote(&db, id, crate::queue::PREFETCH).unwrap(), now);
                }
            } else {
                assert!(result.is_err());
            }
        }
        let jobs = restore_queue(
            &db,
            "UPDATE jobs SET status = 'queued' WHERE status = 'downloading'",
        )
        .unwrap();
        assert_eq!(jobs.len(), 2);
        let mut priorities = jobs.iter().map(|job| job.priority).collect::<Vec<_>>();
        priorities.sort_unstable();
        assert_eq!(priorities, [crate::queue::PREFETCH, crate::queue::PLAY_NOW]);
    }

    #[test]
    fn opens_with_outbox() {
        let conn = open(Path::new(":memory:")).unwrap();
        let size: i64 = conn
            .query_row("SELECT COUNT(*) FROM pending_webhooks", [], |row| {
                row.get(0)
            })
            .unwrap();
        assert_eq!(size, 0);
    }
}
