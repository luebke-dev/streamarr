//! Shared SQLite setup for downloader job stores and their durable webhook outbox.
use rusqlite::{Connection, Result};
use std::path::Path;
use std::sync::{Mutex, MutexGuard};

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

/// Both downloaders persist the scheduling decision before waking the queue.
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
pub fn restore(conn: &Connection, reset: &str) -> Result<Vec<crate::queue::QueueEntry>> {
    let tx = conn.unchecked_transaction()?;
    tx.execute(reset, [])?;
    let entries = {
        let mut stmt =
            tx.prepare("SELECT id, priority, created_at FROM jobs WHERE status = 'queued'")?;
        let rows = stmt.query_map([], |row| {
            Ok(crate::queue::QueueEntry {
                job_id: field(row, 0)?,
                priority: row.get(1)?,
                created_at: field(row, 2)?,
            })
        })?;
        rows.collect::<Result<Vec<_>>>()?
    };
    tx.commit()?;
    Ok(entries)
}

#[cfg(test)]
mod tests {
    use super::*;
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
        assert!(restore(&db, reset).is_err());
        let id = uuid::Uuid::new_v4();
        assert_eq!(
            db.execute(
                "UPDATE jobs SET id = ?1 WHERE status = 'downloading'",
                [id.to_string()]
            )
            .unwrap(),
            1
        );
        assert_eq!(restore(&db, reset).unwrap()[0].job_id, id);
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
        let jobs = restore(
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
