pub mod parts;
use crate::models::job::{Job, JobStatus};
use chrono::{DateTime, Utc};
use rusqlite::{params, Connection};
use std::collections::HashMap;
use std::path::Path;
use std::sync::Mutex;
use streamarr_downloader_common::database::{
    self, counter, field, optional, sql_counter, JobFilter,
};
use uuid::Uuid;

#[derive(Clone, Copy)]
pub struct SavedPrefix {
    pub segments: usize,
    pub bytes: u64,
    pub crc: u32,
}

pub struct Database {
    parts: Option<parts::Parts>,
    pub(crate) conn: std::sync::Arc<Mutex<Connection>>,
}

impl Database {
    pub fn open(path: &Path) -> Result<Self, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::open(path)?;
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS file_prefix (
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

        database::index_jobs(&conn)?;
        let parts = parts::Parts::open(path, &conn)
            .map_err(|error| tracing::warn!(%error, "Using file checkpoints without article cache"))
            .ok();
        Ok(Self {
            parts,
            conn: std::sync::Arc::new(Mutex::new(conn)),
        })
    }

    pub fn prefixes(&self, id: Uuid) -> rusqlite::Result<HashMap<String, SavedPrefix>> {
        let conn = database::lock(&self.conn)?;
        let mut stmt =
            conn.prepare("SELECT name, segments, bytes, crc FROM file_prefix WHERE job=?")?;
        let rows = stmt.query_map([id.to_string()], |r| {
            let saved = SavedPrefix {
                segments: r.get::<_, u32>(1)? as usize,
                bytes: counter(r, 2)?,
                crc: r.get(3)?,
            };
            Ok((r.get(0)?, saved))
        })?;
        rows.collect()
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
        drop(conn);
        self.retire_parts(id, Some((name, segments)));
        Ok(())
    }

    fn retire_parts(&self, id: Uuid, prefix: Option<(&str, usize)>) {
        if let Some(parts) = &self.parts {
            if let Err(error) = parts.purge(id, prefix) {
                tracing::warn!(%error, "Could not retire saved articles");
            }
        }
    }

    pub fn insert_job(&self, job: &Job, nzb_content: &str) -> Result<usize, rusqlite::Error> {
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
                nzb_content,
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

    pub fn promote(&self, id: Uuid, priority: u8) -> rusqlite::Result<u8> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        streamarr_downloader_common::database::promote(&conn, id, priority)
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
        drop(conn);
        if matches!(
            status,
            JobStatus::Completed | JobStatus::Cancelled | JobStatus::Failed
        ) {
            self.retire_parts(*id, None);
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

    const SUMMARY: &'static str = "id, name, status, priority, category, destination,
        progress, error, created_at, started_at, completed_at, total_bytes, downloaded_bytes, speed_bps";

    pub fn list_jobs(&self, filter: JobFilter) -> rusqlite::Result<Vec<Job>> {
        let conn = database::lock(&self.conn)?;
        database::list_jobs(&conn, Self::SUMMARY, filter, row_to_job)
    }

    pub fn get_job(&self, id: &Uuid) -> rusqlite::Result<Option<Job>> {
        use rusqlite::OptionalExtension;
        let conn = database::lock(&self.conn)?;
        conn.query_row(
            &format!("SELECT {} FROM jobs WHERE id=?1", Self::SUMMARY),
            [id.to_string()],
            row_to_job,
        )
        .optional()
    }

    pub fn nzb_content(&self, id: Uuid) -> rusqlite::Result<String> {
        let conn = database::lock(&self.conn)?;
        conn.query_row(
            "SELECT nzb_content FROM jobs WHERE id=?1",
            [id.to_string()],
            |row| row.get(0),
        )
    }

    pub fn load_pending_jobs(&self) -> rusqlite::Result<Vec<Job>> {
        let conn = database::lock(&self.conn)?;
        database::restore(&conn,
            "UPDATE jobs SET status = 'queued', started_at = NULL, speed_bps = 0 WHERE status = 'downloading'",
            Self::SUMMARY, row_to_job)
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
        progress: row.get(6)?,
        error: row.get(7)?,
        created_at: field(row, 8)?,
        started_at: optional(row, 9)?,
        completed_at: optional(row, 10)?,
        total_bytes: counter(row, 11)?,
        downloaded_bytes: counter(row, 12)?,
        speed_bps: counter(row, 13)?,
        processing: None,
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
    fn restart_preserves_priorities_and_pauses_without_loading_payloads() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let mut ids = Vec::new();
        for status in [
            JobStatus::Queued,
            JobStatus::Downloading,
            JobStatus::Paused,
            JobStatus::Completed,
        ] {
            let req = serde_json::from_value(serde_json::json!({"name":"fixture"})).unwrap();
            let job = Job::new(req);
            db.insert_job(&job, &"a".repeat(256 * 1024)).unwrap();
            db.update_job_status(&job.id, &status, None, None, None)
                .unwrap();
            ids.push(job.id);
        }
        let prefetch = streamarr_downloader_common::queue::PREFETCH;
        let play = streamarr_downloader_common::queue::PLAY_NOW;
        assert_eq!(db.promote(ids[0], prefetch).unwrap(), prefetch);
        assert_eq!(db.promote(ids[1], prefetch).unwrap(), prefetch);
        assert_eq!(db.promote(ids[1], play).unwrap(), play);
        let jobs = db.load_pending_jobs().unwrap();
        assert_eq!(jobs.len(), 2);
        assert!(jobs.iter().all(|job| job.status == JobStatus::Queued));
        assert_eq!(db.get_job(&ids[0]).unwrap().unwrap().priority, prefetch);
        assert_eq!(db.get_job(&ids[1]).unwrap().unwrap().priority, play);
        assert_eq!(
            db.get_job(&ids[2]).unwrap().unwrap().status,
            JobStatus::Paused
        );
        let live = db.list_jobs(JobFilter { active_only: true }).unwrap();
        assert_eq!(live.len(), 3);
        assert!(serde_json::to_string(&live).unwrap().len() < 2048);
        assert_eq!(db.nzb_content(ids[1]).unwrap().len(), 256 * 1024);
    }

    #[test]
    fn replaying_a_submission_keeps_one_job_and_its_original_payload() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let id = Uuid::new_v4();
        for (index, label) in ["original", "other"].into_iter().enumerate() {
            let req: crate::models::job::CreateJobRequest =
                serde_json::from_value(serde_json::json!({"job_id":id, "name": label})).unwrap();
            let job = Job::new(req);
            assert_eq!(job.id, id);
            assert_eq!(db.insert_job(&job, label).unwrap(), 1 - index);
        }
        let stored = db.get_job(&id).unwrap().unwrap();
        assert_eq!(stored.name, "original");
        assert_eq!(db.nzb_content(id).unwrap(), "original");
    }
}
