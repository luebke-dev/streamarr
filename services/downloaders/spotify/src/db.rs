use crate::models::job::Job;
use rusqlite::{Connection, OptionalExtension, params};
use std::path::Path;
use std::sync::Mutex;
use streamarr_downloader_common::database::{field, optional};
use uuid::Uuid;

pub struct Database {
    conn: std::sync::Arc<Mutex<Connection>>,
}

impl Database {
    pub fn open(path: &Path) -> Result<Self, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::open(path)?;
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                track_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                priority INTEGER NOT NULL DEFAULT 5,
                category TEXT,
                destination TEXT,
                webhook_url TEXT,
                progress REAL NOT NULL DEFAULT 0,
                path TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT,
                file_size INTEGER
            );",
        )?;

        // Migrate old tables that used 'done' status
        conn.execute(
            "UPDATE jobs SET status = 'completed' WHERE status = 'done'",
            [],
        )?;

        Ok(Self {
            conn: std::sync::Arc::new(Mutex::new(conn)),
        })
    }

    pub fn insert_job(&self, job: &Job) -> rusqlite::Result<()> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.execute(
            "INSERT INTO jobs (id, track_id, status, priority, category, destination, webhook_url,
             progress, path, error, created_at, started_at, completed_at, file_size)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14)",
            params![
                job.id.to_string(),
                job.track_id,
                job.status.as_str(),
                job.priority,
                job.category,
                job.destination,
                job.webhook_url,
                job.progress,
                job.path,
                job.error,
                job.created_at.to_rfc3339(),
                job.started_at.map(|t| t.to_rfc3339()),
                job.completed_at.map(|t| t.to_rfc3339()),
                job.file_size,
            ],
        )?;
        Ok(())
    }

    pub fn update_job(&self, job: &Job) -> rusqlite::Result<()> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.execute(
            "UPDATE jobs SET status = ?1, progress = ?2, path = ?3, error = ?4,
                            started_at = ?5, completed_at = ?6, file_size = ?7
             WHERE id = ?8",
            params![
                job.status.as_str(),
                job.progress,
                job.path,
                job.error,
                job.started_at.map(|t| t.to_rfc3339()),
                job.completed_at.map(|t| t.to_rfc3339()),
                job.file_size,
                job.id.to_string(),
            ],
        )?;
        Ok(())
    }

    pub fn get_job(&self, id: Uuid) -> rusqlite::Result<Option<Job>> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.query_row(
            "SELECT id, track_id, status, priority, category, destination, webhook_url,
                    progress, path, error, created_at, started_at, completed_at, file_size
             FROM jobs WHERE id = ?1",
            params![id.to_string()],
            row_to_job,
        )
        .optional()
    }

    pub fn get_all_jobs(&self) -> rusqlite::Result<Vec<Job>> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        let mut stmt = conn.prepare(
            "SELECT id, track_id, status, priority, category, destination, webhook_url,
                        progress, path, error, created_at, started_at, completed_at, file_size
                 FROM jobs ORDER BY created_at DESC",
        )?;
        let rows = stmt.query_map([], row_to_job)?;
        rows.collect()
    }

    pub fn delete_job(&self, id: Uuid) -> rusqlite::Result<bool> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        let rows = conn.execute("DELETE FROM jobs WHERE id = ?1", params![id.to_string()])?;
        Ok(rows > 0)
    }

    pub fn load_pending_jobs(&self) -> rusqlite::Result<Vec<crate::models::job::QueueEntry>> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        streamarr_downloader_common::database::restore(
            &conn,
            "UPDATE jobs SET status = 'queued', started_at = NULL, progress = 0 WHERE status = 'downloading'",
        )
    }

    pub fn outbox(&self) -> streamarr_downloader_common::Outbox {
        streamarr_downloader_common::Outbox::new(self.conn.clone())
    }
}

fn row_to_job(row: &rusqlite::Row) -> rusqlite::Result<Job> {
    Ok(Job {
        id: field(row, 0)?,
        track_id: row.get(1)?,
        status: field(row, 2)?,
        priority: row.get::<_, u8>(3)?,
        category: row.get(4)?,
        destination: row.get(5)?,
        webhook_url: row.get(6)?,
        progress: row.get(7)?,
        path: row.get(8)?,
        error: row.get(9)?,
        created_at: field(row, 10)?,
        started_at: optional(row, 11)?,
        completed_at: optional(row, 12)?,
        file_size: row.get(13)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn distinguishes_unknown_jobs_from_storage_failure() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let id = Uuid::new_v4();
        assert!(db.get_job(id).unwrap().is_none());
        assert!(db.get_all_jobs().unwrap().is_empty());
        db.conn
            .lock()
            .unwrap()
            .execute("DROP TABLE jobs", [])
            .unwrap();
        assert!(db.get_job(id).is_err());
        assert!(db.get_all_jobs().is_err());
    }
}
