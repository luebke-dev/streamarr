use crate::error::AppError;
use crate::models::job::{Job, JobStatus, TorrentSource};
use rusqlite::{params, Connection};
use std::path::Path;
use std::sync::Mutex;
use streamarr_downloader_common::database::{
    self, counter, field, optional, sql_counter, JobFilter,
};
use streamarr_downloader_common::queue::{JobAction, PriorityQueue, QueueEntry, Slot};
use uuid::Uuid;

pub struct Database {
    pub(crate) conn: std::sync::Arc<Mutex<Connection>>,
}

impl Database {
    pub fn open(path: &Path) -> Result<Self, rusqlite::Error> {
        let conn = database::open(path)?;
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

    pub fn insert_job(
        &self,
        job: &Job,
        source: &TorrentSource,
        queue: &PriorityQueue,
    ) -> rusqlite::Result<usize> {
        let (magnet, content) = match source {
            TorrentSource::Magnet(uri) => (Some(uri), None),
            TorrentSource::Metadata(encoded) => (None, Some(encoded)),
        };
        let conn = database::lock(&self.conn)?;
        let inserted = conn.execute(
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
                magnet,
                content,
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
        )?;
        if inserted == 1 {
            queue.push(job.entry());
        }
        Ok(inserted)
    }

    fn find(conn: &Connection, id: Uuid) -> Result<Job, AppError> {
        database::get_job(conn, Self::SUMMARY, id, row_to_job)?
            .ok_or_else(|| AppError::JobNotFound(id.to_string()))
    }

    pub fn promote(&self, id: Uuid, priority: u8, queue: &PriorityQueue) -> Result<Job, AppError> {
        let conn = database::lock(&self.conn)?;
        let mut job = Self::find(&conn, id)?;
        if job.priority < priority
            && matches!(job.status, JobStatus::Queued | JobStatus::Downloading)
        {
            job.priority = database::promote(&conn, id, priority)?;
            queue.promote(id, job.priority);
        }
        Ok(job)
    }

    pub fn change(
        &self,
        id: Uuid,
        action: JobAction,
        queue: &PriorityQueue,
    ) -> Result<Job, AppError> {
        // Queue mutations and SQLite writes follow the same ordering, including
        // repeated or concurrent requests for the same transfer.
        let conn = database::lock(&self.conn)?;
        let job = Self::find(&conn, id)?;
        let status = job.status.as_str();
        let next = action.target(status).ok_or(AppError::JobConflict)?;
        if next == status {
            return Ok(job);
        }
        conn.execute(
            "UPDATE jobs SET status=?2, download_speed=0, upload_speed=0,
                 peers_connected=0, seeds_connected=0 WHERE id=?1",
            params![id.to_string(), next],
        )?;
        queue.reschedule(job.entry(), action);
        Self::find(&conn, id)
    }

    /// Taking a slot alone does not grant a worker ownership of a job.
    pub fn claim(&self, slot: &Slot) -> rusqlite::Result<Option<Job>> {
        let conn = database::lock(&self.conn)?;
        database::claim_job(&conn, slot, Self::SUMMARY, row_to_job)
    }

    pub fn update_job(&self, job: &Job) -> rusqlite::Result<bool> {
        let conn = database::lock(&self.conn)?;
        let changed = conn.execute(
            "UPDATE jobs SET status = ?1, progress = ?2, error = ?3,
                            started_at = ?4, completed_at = ?5,
                            total_bytes = ?6, downloaded_bytes = ?7, uploaded_bytes = ?8,
                            download_speed = ?9, upload_speed = ?10,
                            peers_connected = ?11, seeds_connected = ?12,
                            destination = ?13
             WHERE id = ?14 AND status IN ('downloading','seeding')",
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
                job.destination,
                job.id.to_string(),
            ],
        )?;
        Ok(changed != 0)
    }

    const SUMMARY: &'static str = "id, name, status, priority, category, destination,
        info_hash, progress, error, created_at, started_at, completed_at, total_bytes,
        downloaded_bytes, uploaded_bytes, download_speed, upload_speed, peers_connected, seeds_connected";

    pub fn get_job(&self, id: Uuid) -> rusqlite::Result<Option<Job>> {
        let conn = database::lock(&self.conn)?;
        database::get_job(&conn, Self::SUMMARY, id, row_to_job)
    }

    pub fn list_jobs(&self, filter: JobFilter) -> rusqlite::Result<Vec<Job>> {
        let conn = database::lock(&self.conn)?;
        database::list_jobs(&conn, Self::SUMMARY, filter, row_to_job)
    }

    // Only the worker fetches these fields, once when it starts a transfer.
    pub fn source(&self, id: Uuid) -> rusqlite::Result<Option<TorrentSource>> {
        let conn = database::lock(&self.conn)?;
        conn.query_row(
            "SELECT magnet_uri, torrent_content FROM jobs WHERE id=?1",
            [id.to_string()],
            |row| {
                if let Some(uri) = row.get(0)? {
                    return Ok(Some(TorrentSource::Magnet(uri)));
                }
                Ok(row
                    .get::<_, Option<String>>(1)?
                    .map(TorrentSource::Metadata))
            },
        )
    }

    pub fn load_pending_jobs(&self) -> rusqlite::Result<Vec<QueueEntry>> {
        let conn = database::lock(&self.conn)?;
        database::restore_queue(&conn,
            "UPDATE jobs SET status = 'queued', download_speed=0, upload_speed=0, peers_connected=0, seeds_connected=0 WHERE status IN ('downloading','seeding')",
        )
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
        info_hash: row.get(6)?,
        progress: row.get(7)?,
        error: row.get(8)?,
        created_at: field(row, 9)?,
        started_at: optional(row, 10)?,
        completed_at: optional(row, 11)?,
        total_bytes: counter(row, 12)?,
        downloaded_bytes: counter(row, 13)?,
        uploaded_bytes: counter(row, 14)?,
        download_speed: counter(row, 15)?,
        upload_speed: counter(row, 16)?,
        peers_connected: row.get(17)?,
        seeds_connected: row.get(18)?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;
    use streamarr_downloader_common::queue::SlotState;

    #[test]
    fn status_queries_skip_private_sources_even_if_corrupt() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let req = serde_json::from_value(serde_json::json!({"name":"job"})).unwrap();
        let mut job = Job::new(req, "fallback".into(), None);
        let source = TorrentSource::Metadata("private".into());
        let queue = Arc::new(PriorityQueue::new());
        db.insert_job(&job, &source, &queue).unwrap();
        assert!(
            matches!(db.source(job.id).unwrap(),Some(TorrentSource::Metadata(data)) if data=="private")
        );
        // Reading this as a String would fail. Public queries must not select it.
        db.conn
            .lock()
            .unwrap()
            .execute("UPDATE jobs SET torrent_content=x'ff'", [])
            .unwrap();
        assert!(db.source(job.id).is_err());
        let live = || db.list_jobs(JobFilter { active_only: true }).unwrap();
        let jobs = live();
        assert_eq!(jobs.len(), 1);
        let single = serde_json::to_value(db.get_job(job.id).unwrap().unwrap()).unwrap();
        assert_eq!(single, serde_json::to_value(&jobs[0]).unwrap());
        assert_eq!(single["name"], "job");
        assert!(single.get("magnet_uri").is_none());
        assert!(single.get("torrent_content").is_none());
        let slot = queue.next(1, true).unwrap();
        job = db.claim(&slot).unwrap().unwrap();
        job.status = JobStatus::Completed;
        assert!(db.update_job(&job).unwrap());
        assert!(matches!(
            db.change(job.id, JobAction::Cancel, &queue),
            Err(AppError::JobConflict)
        ));
        assert_eq!(
            db.get_job(job.id).unwrap().unwrap().status,
            crate::models::job::JobStatus::Completed
        );
        assert!(live().is_empty());
        assert_eq!(db.list_jobs(JobFilter::default()).unwrap().len(), 1);
    }

    #[test]
    fn cancellation_wins_over_a_late_worker_update() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let req = serde_json::from_value(serde_json::json!({})).unwrap();
        let mut job = Job::new(req, "job".into(), None);
        let queue = Arc::new(PriorityQueue::new());
        db.insert_job(&job, &TorrentSource::Magnet("private".into()), &queue)
            .unwrap();
        let slot = queue.next(1, true).unwrap();
        job = db.claim(&slot).unwrap().unwrap();
        assert_eq!(slot.state(), SlotState::Running);
        db.change(job.id, JobAction::Cancel, &queue).unwrap();
        for status in [
            JobStatus::Downloading,
            JobStatus::Completed,
            JobStatus::Failed,
        ] {
            job.status = status;
            assert!(!db.update_job(&job).unwrap());
            assert_eq!(slot.state(), SlotState::Revoked);
        }
    }

    #[test]
    fn replaying_a_submission_keeps_one_job_and_its_original_payload() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let id = Uuid::new_v4();
        for (index, label) in ["original", "other"].into_iter().enumerate() {
            let req: crate::models::job::CreateJobRequest =
                serde_json::from_value(serde_json::json!({"job_id":id, "name": label})).unwrap();
            let job = Job::new(req, label.into(), None);
            assert_eq!(job.id, id);
            assert_eq!(
                db.insert_job(
                    &job,
                    &TorrentSource::Magnet(label.to_string()),
                    &PriorityQueue::new()
                )
                .unwrap(),
                1 - index
            );
        }
        let stored = db.get_job(id).unwrap().unwrap();
        assert_eq!(stored.name, "original");
        assert!(
            matches!(db.source(id).unwrap(), Some(TorrentSource::Magnet(uri)) if uri=="original")
        );
        assert!(!serde_json::to_string(&stored)
            .unwrap()
            .contains("magnet_uri"));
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

#[cfg(test)]
mod controls {
    use super::*;
    use std::sync::Arc;
    use streamarr_downloader_common::queue::SlotState;

    fn queued(db: &Database, queue: &PriorityQueue, priority: u8) -> Job {
        let request = serde_json::from_value(serde_json::json!({"priority":priority})).unwrap();
        let job = Job::new(request, "job".into(), None);
        db.insert_job(&job, &TorrentSource::Magnet("fixture".into()), queue)
            .unwrap();
        job
    }

    #[test]
    fn paused_while_queued_stays_out_of_the_restored_queue() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let queue = Arc::new(PriorityQueue::new());
        let id = queued(&db, &queue, 9).id;
        let other = queued(&db, &queue, 2).id;
        for _ in 0..2 {
            let paused = db.change(id, JobAction::Pause, &queue).unwrap();
            assert_eq!(paused.status, JobStatus::Paused);
        }
        assert_eq!(queue.len(), 1);
        let restored = db.load_pending_jobs().unwrap();
        assert_eq!(restored.len(), 1);
        assert_eq!(restored[0].job_id, other);
        assert_eq!(queue.next(1, true).unwrap().job_id, other);
        assert!(db
            .list_jobs(JobFilter { active_only: true })
            .unwrap()
            .iter()
            .any(|j| j.id == id && j.status == JobStatus::Paused));
        assert_eq!(db.promote(id, 10, &queue).unwrap().priority, 9);
        assert_eq!(queue.len(), 0);
        db.change(id, JobAction::Cancel, &queue).unwrap();
        assert!(matches!(
            db.change(id, JobAction::Resume, &queue),
            Err(AppError::JobConflict)
        ));
        assert!(matches!(
            db.change(Uuid::new_v4(), JobAction::Pause, &queue),
            Err(AppError::JobNotFound(_))
        ));
    }

    #[test]
    fn rapid_concurrent_resumes_wait_for_the_old_slot_and_cannot_duplicate_a_job() {
        let db = Database::open(Path::new(":memory:")).unwrap();
        let queue = Arc::new(PriorityQueue::new());
        let id = queued(&db, &queue, 10).id;
        let slot = queue.next(1, true).unwrap();
        let mut job = db.claim(&slot).unwrap().unwrap();
        job.progress = 50.0;
        job.downloaded_bytes = 16_384;
        job.download_speed = 100;
        job.peers_connected = 3;
        db.update_job(&job).unwrap();

        let paused = db.change(id, JobAction::Pause, &queue).unwrap();
        assert_eq!((paused.progress, paused.downloaded_bytes), (50.0, 16_384));
        assert_eq!((paused.download_speed, paused.peers_connected), (0, 0));
        job.status = JobStatus::Completed;
        assert!(!db.update_job(&job).unwrap());
        std::thread::scope(|scope| {
            for _ in 0..8 {
                scope.spawn(|| {
                    let result = db.change(id, JobAction::Resume, &queue).unwrap();
                    assert_eq!((result.status, result.priority), (JobStatus::Queued, 10));
                });
            }
        });
        assert_eq!(slot.state(), SlotState::Revoked);
        assert!(db.claim(&slot).unwrap().is_none());
        assert!(!db.update_job(&job).unwrap());
        assert!(queue.next(1, true).is_none());
        drop(slot);
        assert_eq!(queue.len(), 1);
        let slot = queue.next(1, true).unwrap();
        assert_eq!(slot.job_id, id);
        assert_eq!(db.claim(&slot).unwrap().unwrap().progress, 50.0);
        assert!(db.claim(&slot).unwrap().is_none());
        assert_eq!(
            db.change(id, JobAction::Resume, &queue).unwrap().status,
            JobStatus::Downloading
        );
        drop(slot);
        assert!(queue.is_empty());
    }
}
