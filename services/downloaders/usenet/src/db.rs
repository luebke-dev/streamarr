use crate::models::job::{Job, JobStatus};
use chrono::{DateTime, Utc};
use rusqlite::{params, Connection};
use std::path::Path;
use std::sync::Mutex;
use streamarr_downloader_common::database::{counter, field, optional, sql_counter};
use uuid::Uuid;

pub struct Database {
    conn: std::sync::Arc<Mutex<Connection>>,
}

impl Database {
    pub fn open(path: &Path) -> Result<Self, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::open(path)?;
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS queue_control (
                id INTEGER PRIMARY KEY CHECK(id=1),
                paused INTEGER NOT NULL
            );
            INSERT OR IGNORE INTO queue_control VALUES(1,0);
            CREATE TABLE IF NOT EXISTS file_prefix (
                job TEXT NOT NULL, name TEXT NOT NULL, segments INTEGER NOT NULL,
                bytes INTEGER NOT NULL, crc INTEGER NOT NULL, PRIMARY KEY(job,name)
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                status TEXT NOT NULL,
                priority INTEGER NOT NULL,
                category TEXT,
                destination TEXT,
                nzb_content TEXT NOT NULL,
                progress REAL NOT NULL DEFAULT 0,
                error TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                completed_at TEXT,
                total_bytes INTEGER NOT NULL DEFAULT 0,
                downloaded_bytes INTEGER NOT NULL DEFAULT 0
            );
            CREATE TRIGGER IF NOT EXISTS purge_prefix AFTER UPDATE OF status ON jobs
            WHEN NEW.status IN ('completed','cancelled','failed')
            BEGIN DELETE FROM file_prefix WHERE job=NEW.id; END;",
        )?;

        // Idempotent migrations for columns added after the initial schema.
        // SQLite has no "ADD COLUMN IF NOT EXISTS", so check pragma first.
        let has_speed = conn
            .prepare("SELECT 1 FROM pragma_table_info('jobs') WHERE name = 'speed_bps'")?
            .query_map([], |_| Ok(()))?
            .next()
            .transpose()?
            .is_some();
        if !has_speed {
            conn.execute(
                "ALTER TABLE jobs ADD COLUMN speed_bps INTEGER NOT NULL DEFAULT 0",
                [],
            )?;
        }

        Ok(Self {
            conn: std::sync::Arc::new(Mutex::new(conn)),
        })
    }

    pub fn has_prefix(&self, id: Uuid) -> rusqlite::Result<bool> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.query_row(
            "SELECT EXISTS(SELECT 1 FROM file_prefix WHERE job=?)",
            [id.to_string()],
            |r| r.get(0),
        )
    }

    pub fn prefix(&self, id: Uuid, name: &str) -> rusqlite::Result<Option<(usize, u64, u32)>> {
        use rusqlite::OptionalExtension;
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.query_row(
            "SELECT segments, bytes, crc FROM file_prefix WHERE job=? AND name=?",
            params![id.to_string(), name],
            |r| Ok((r.get::<_, u32>(0)? as usize, counter(r, 1)?, r.get(2)?)),
        )
        .optional()
    }

    pub fn save_prefix(
        &self,
        id: Uuid,
        name: &str,
        segments: usize,
        bytes: u64,
        crc: u32,
    ) -> rusqlite::Result<()> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.execute(
            "INSERT OR REPLACE INTO file_prefix VALUES(?,?,?,?,?)",
            params![
                id.to_string(),
                name,
                sql_counter(segments as u64)?,
                sql_counter(bytes)?,
                crc
            ],
        )?;
        Ok(())
    }

    pub fn queue_paused(&self) -> Result<bool, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.query_row("SELECT paused FROM queue_control WHERE id=1", [], |row| {
            row.get(0)
        })
    }

    pub fn save_pause(&self, paused: bool) -> Result<(), rusqlite::Error> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.execute(
            "UPDATE queue_control SET paused=?1 WHERE id=1 AND paused<>?1",
            [paused],
        )?;
        Ok(())
    }

    pub fn insert_job(&self, job: &Job) -> Result<usize, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.execute(
            "INSERT INTO jobs (id, name, status, priority, category, destination,
             nzb_content, progress, error, created_at, started_at, completed_at, total_bytes, downloaded_bytes, speed_bps)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15) ON CONFLICT(id) DO NOTHING",
            params![
                job.id.to_string(),
                job.name,
                status_to_str(&job.status),
                job.priority,
                job.category,
                job.destination,
                job.nzb_content,
                job.progress,
                job.error,
                job.created_at.to_rfc3339(),
                job.started_at.map(|t| t.to_rfc3339()),
                job.completed_at.map(|t| t.to_rfc3339()),
                sql_counter(job.total_bytes)?,
                sql_counter(job.downloaded_bytes)?,
                sql_counter(job.speed_bps)?,
            ],
        )
    }

    pub fn promote(&self, id: &Uuid) -> rusqlite::Result<()> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        streamarr_downloader_common::database::promote(&conn, *id)
    }

    pub fn update_job_status(
        &self,
        id: &Uuid,
        status: &JobStatus,
        error: Option<&str>,
        started_at: Option<DateTime<Utc>>,
        completed_at: Option<DateTime<Utc>>,
    ) -> Result<(), rusqlite::Error> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        let updated=conn.execute(
            "UPDATE jobs SET speed_bps = 0, status = ?1, error = ?2, started_at = ?3, completed_at = ?4 WHERE id = ?5",
            params![
                status_to_str(status),
                error,
                started_at.map(|t| t.to_rfc3339()),
                completed_at.map(|t| t.to_rfc3339()),
                id.to_string(),
            ],
        )?;
        if updated != 1 {
            return Err(rusqlite::Error::QueryReturnedNoRows);
        }
        Ok(())
    }

    pub fn update_job_progress(
        &self,
        id: &Uuid,
        progress: f64,
        downloaded_bytes: u64,
        total_bytes: u64,
        speed_bps: u64,
    ) -> Result<(), rusqlite::Error> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.execute(
            "UPDATE jobs SET progress = ?1, downloaded_bytes = ?2, total_bytes = ?3, speed_bps = ?4 WHERE id = ?5 AND status IN ('downloading','completed')",
            params![
                progress,
                sql_counter(downloaded_bytes)?,
                sql_counter(total_bytes)?,
                sql_counter(speed_bps)?,
                id.to_string(),
            ],
        )?;
        Ok(())
    }

    pub fn get_all_jobs(&self) -> Result<Vec<Job>, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        let mut stmt = conn.prepare(
            "SELECT id, name, status, priority, category, destination,
             '' AS nzb_content, progress, error, created_at, started_at, completed_at,
             total_bytes, downloaded_bytes, speed_bps FROM jobs ORDER BY created_at DESC",
        )?;

        let jobs = stmt
            .query_map([], row_to_job)?
            .collect::<Result<Vec<_>, _>>()?;

        Ok(jobs)
    }

    pub fn get_job(&self, id: &Uuid) -> Result<Option<Job>, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        let mut stmt = conn.prepare(
            "SELECT id, name, status, priority, category, destination,
             nzb_content, progress, error, created_at, started_at, completed_at,
             total_bytes, downloaded_bytes, speed_bps FROM jobs WHERE id = ?1",
        )?;

        let mut rows = stmt.query_map(params![id.to_string()], row_to_job)?;
        match rows.next() {
            Some(Ok(job)) => Ok(Some(job)),
            Some(Err(e)) => Err(e),
            None => Ok(None),
        }
    }

    /// Load jobs that need to be re-queued after restart.
    /// Resets `downloading` jobs back to `queued`.
    pub fn load_pending_jobs(&self) -> Result<Vec<Job>, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;

        // Reset downloading -> queued
        conn.execute(
            "UPDATE jobs SET status = 'queued', started_at = NULL, speed_bps = 0 WHERE status = 'downloading'",
            [],
        )?;

        let mut stmt = conn.prepare(
            "SELECT id, name, status, priority, category, destination,
             nzb_content, progress, error, created_at, started_at, completed_at,
             total_bytes, downloaded_bytes, speed_bps FROM jobs WHERE status = 'queued' ORDER BY priority DESC, created_at ASC",
        )?;

        let jobs = stmt
            .query_map([], row_to_job)?
            .collect::<Result<Vec<_>, _>>()?;

        Ok(jobs)
    }

    pub async fn network(
        &self,
        auth: &streamarr_downloader_common::auth::ServiceAuth,
    ) -> std::io::Result<crate::api::DownloadNetwork> {
        streamarr_downloader_common::vpn::Network::open(self.conn.clone(), auth).await
    }

    pub fn outbox(&self) -> streamarr_downloader_common::Outbox {
        streamarr_downloader_common::Outbox::new(self.conn.clone())
    }
}

fn row_to_job(row: &rusqlite::Row) -> Result<Job, rusqlite::Error> {
    Ok(Job {
        id: field(row, 0)?,
        name: row.get(1)?,
        status: field(row, 2)?,
        priority: row.get::<_, u8>(3)?,
        category: row.get(4)?,
        destination: row.get(5)?,
        nzb_content: row.get(6)?,
        progress: row.get(7)?,
        error: row.get(8)?,
        created_at: field(row, 9)?,
        started_at: optional(row, 10)?,
        completed_at: optional(row, 11)?,
        total_bytes: counter(row, 12)?,
        downloaded_bytes: counter(row, 13)?,
        speed_bps: counter(row, 14)?,
    })
}

fn status_to_str(status: &JobStatus) -> &'static str {
    match status {
        JobStatus::Queued => "queued",
        JobStatus::Downloading => "downloading",
        JobStatus::Paused => "paused",
        JobStatus::Completed => "completed",
        JobStatus::Failed => "failed",
        JobStatus::Cancelled => "cancelled",
    }
}

#[cfg(test)]
mod submission_tests {
    use super::*;
    #[test]
    fn replaying_a_submission_keeps_one_job_and_its_original_payload() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let id = Uuid::new_v4();
        for (index, label) in ["original", "other"].into_iter().enumerate() {
            let req: crate::models::job::CreateJobRequest =
                serde_json::from_value(serde_json::json!({"job_id":id, "name": label})).unwrap();
            let job = Job::new(req, "test".into());
            assert_eq!(job.id, id);
            assert_eq!(db.insert_job(&job).unwrap(), 1 - index);
        }
        let stored = db.get_job(&id).unwrap().unwrap();
        assert_eq!(stored.name, "original");
    }
}
