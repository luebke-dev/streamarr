use crate::models::job::Job;
use rusqlite::{params, Connection, OptionalExtension};
use std::path::Path;
use std::sync::Mutex;
use streamarr_downloader_common::database::{
    self, counter, field, optional, sql_counter, JobFilter,
};
use uuid::Uuid;

pub struct Database {
    pub(crate) conn: std::sync::Arc<Mutex<Connection>>,
}

impl Database {
    pub fn open(path: &Path) -> Result<Self, rusqlite::Error> {
        let conn = streamarr_downloader_common::database::open(path)?;
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS jobs (
                id                  TEXT PRIMARY KEY,
                name                TEXT NOT NULL,
                status              TEXT NOT NULL DEFAULT 'queued',
                priority            INTEGER NOT NULL DEFAULT 5,
                category            TEXT,
                destination         TEXT,
                magnet_uri          TEXT,
                torrent_content     TEXT,
                info_hash           TEXT,
                progress            REAL NOT NULL DEFAULT 0.0,
                error               TEXT,
                created_at          TEXT NOT NULL,
                started_at          TEXT,
                completed_at        TEXT,
                total_bytes         INTEGER NOT NULL DEFAULT 0,
                downloaded_bytes    INTEGER NOT NULL DEFAULT 0,
                uploaded_bytes      INTEGER NOT NULL DEFAULT 0,
                download_speed      INTEGER NOT NULL DEFAULT 0,
                upload_speed        INTEGER NOT NULL DEFAULT 0,
                peers_connected     INTEGER NOT NULL DEFAULT 0,
                seeds_connected     INTEGER NOT NULL DEFAULT 0
            );",
        )?;

        database::index_jobs(&conn)?;
        Ok(Self {
            conn: std::sync::Arc::new(Mutex::new(conn)),
        })
    }

    pub fn insert_job(&self, job: &Job) -> rusqlite::Result<usize> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.execute(
            "INSERT INTO jobs (id, name, status, priority, category, destination,
                              magnet_uri, torrent_content, info_hash, progress, error,
                              created_at, started_at, completed_at,
                              total_bytes, downloaded_bytes, uploaded_bytes,
                              download_speed, upload_speed, peers_connected, seeds_connected)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14,
                     ?15, ?16, ?17, ?18, ?19, ?20, ?21) ON CONFLICT(id) DO NOTHING",
            params![
                job.id.to_string(),
                job.name,
                job.status.as_str(),
                job.priority,
                job.category,
                job.destination,
                job.magnet_uri,
                job.torrent_content,
                job.info_hash,
                job.progress,
                job.error,
                job.created_at.to_rfc3339(),
                job.started_at.map(|t| t.to_rfc3339()),
                job.completed_at.map(|t| t.to_rfc3339()),
                sql_counter(job.total_bytes)?,
                sql_counter(job.downloaded_bytes)?,
                sql_counter(job.uploaded_bytes)?,
                sql_counter(job.download_speed)?,
                sql_counter(job.upload_speed)?,
                job.peers_connected,
                job.seeds_connected,
            ],
        )
    }

    pub fn promote(&self, id: Uuid, priority: u8) -> rusqlite::Result<u8> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        streamarr_downloader_common::database::promote(&conn, id, priority)
    }

    pub fn update_job(&self, job: &Job) -> rusqlite::Result<()> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.execute(
            "UPDATE jobs SET status = ?1, progress = ?2, error = ?3,
                            started_at = ?4, completed_at = ?5,
                            total_bytes = ?6, downloaded_bytes = ?7, uploaded_bytes = ?8,
                            download_speed = ?9, upload_speed = ?10,
                            peers_connected = ?11, seeds_connected = ?12,
                            info_hash = ?13
             WHERE id = ?14 AND status <> 'cancelled'",
            params![
                job.status.as_str(),
                job.progress,
                job.error,
                job.started_at.map(|t| t.to_rfc3339()),
                job.completed_at.map(|t| t.to_rfc3339()),
                sql_counter(job.total_bytes)?,
                sql_counter(job.downloaded_bytes)?,
                sql_counter(job.uploaded_bytes)?,
                sql_counter(job.download_speed)?,
                sql_counter(job.upload_speed)?,
                job.peers_connected,
                job.seeds_connected,
                job.info_hash,
                job.id.to_string(),
            ],
        )?;
        Ok(())
    }

    pub fn get_job(&self, id: Uuid) -> rusqlite::Result<Option<Job>> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        conn.query_row(
            "SELECT id, name, status, priority, category, destination,
                    magnet_uri, torrent_content, info_hash, progress, error,
                    created_at, started_at, completed_at,
                    total_bytes, downloaded_bytes, uploaded_bytes,
                    download_speed, upload_speed, peers_connected, seeds_connected
             FROM jobs WHERE id = ?1",
            params![id.to_string()],
            row_to_job,
        )
        .optional()
    }

    pub fn list_jobs(&self, filter: JobFilter) -> rusqlite::Result<Vec<Job>> {
        let conn = database::lock(&self.conn)?;
        // Descriptors and magnets belong only to the transfer worker.
        database::list_jobs(
            &conn,
            "id, name, status, priority, category, destination,
             NULL, NULL, info_hash, progress, error, created_at, started_at, completed_at,
             total_bytes, downloaded_bytes, uploaded_bytes, download_speed, upload_speed,
             peers_connected, seeds_connected",
            filter,
            row_to_job,
        )
    }

    pub fn load_pending_jobs(&self) -> rusqlite::Result<Vec<crate::models::job::QueueEntry>> {
        let conn = streamarr_downloader_common::database::lock(&self.conn)?;
        database::restore_queue(&conn,
            "UPDATE jobs SET status = 'queued', started_at = NULL, progress = 0, downloaded_bytes = 0 WHERE status = 'downloading'",
        )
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

fn row_to_job(row: &rusqlite::Row) -> rusqlite::Result<Job> {
    Ok(Job {
        id: field(row, 0)?,
        name: row.get(1)?,
        status: field(row, 2)?,
        priority: row.get(3)?,
        category: row.get(4)?,
        destination: row.get(5)?,
        magnet_uri: row.get(6)?,
        torrent_content: row.get(7)?,
        info_hash: row.get(8)?,
        progress: row.get(9)?,
        error: row.get(10)?,
        created_at: field(row, 11)?,
        started_at: optional(row, 12)?,
        completed_at: optional(row, 13)?,
        total_bytes: counter(row, 14)?,
        downloaded_bytes: counter(row, 15)?,
        uploaded_bytes: counter(row, 16)?,
        download_speed: counter(row, 17)?,
        upload_speed: counter(row, 18)?,
        peers_connected: row.get(19)?,
        seeds_connected: row.get(20)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn status_lists_do_not_load_or_expose_source_data() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let req = serde_json::from_value(
            serde_json::json!({"name":"job","magnet_uri":"private", "torrent_content":"data"}),
        )
        .unwrap();
        let mut job = Job::new(&req, "job".into(), None);
        db.insert_job(&job).unwrap();
        let live = || db.list_jobs(JobFilter { active_only: true }).unwrap();
        let jobs = live();
        assert_eq!(jobs.len(), 1);
        assert!(jobs[0].magnet_uri.is_none() && jobs[0].torrent_content.is_none());
        let stored = db.get_job(job.id).unwrap().unwrap();
        assert_eq!(stored.torrent_content.as_deref(), Some("data"));
        assert_eq!(stored.magnet_uri.as_deref(), Some("private"));
        job.status = crate::models::job::JobStatus::Completed;
        db.update_job(&job).unwrap();
        assert!(live().is_empty());
        assert_eq!(db.list_jobs(JobFilter::default()).unwrap().len(), 1);
    }

    #[test]
    fn replaying_a_submission_keeps_one_job_and_its_original_payload() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let id = Uuid::new_v4();
        for (index, label) in ["original", "other"].into_iter().enumerate() {
            let req: crate::models::job::CreateJobRequest =
                serde_json::from_value(serde_json::json!({"job_id":id, "name": label})).unwrap();
            let job = Job::new(&req, label.into(), None);
            assert_eq!(job.id, id);
            assert_eq!(db.insert_job(&job).unwrap(), 1 - index);
        }
        let stored = db.get_job(id).unwrap().unwrap();
        assert_eq!(stored.name, "original");
    }

    #[test]
    fn distinguishes_unknown_jobs_from_storage_failure() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let id = Uuid::new_v4();
        assert!(db.get_job(id).unwrap().is_none());
        assert!(db.list_jobs(JobFilter::default()).unwrap().is_empty());
        db.conn
            .lock()
            .unwrap()
            .execute("DROP TABLE jobs", [])
            .unwrap();
        assert!(db.get_job(id).is_err());
        assert!(db.list_jobs(JobFilter::default()).is_err());
    }
}
