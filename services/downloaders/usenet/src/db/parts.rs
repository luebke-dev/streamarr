//! Bounded, disposable storage for articles beyond the last synced file prefix.
//! Keep large blobs off the job database and out of the media staging directory.
//! The immutable NZB fixes each (job, filename, ordinal) even if the configured
//! number of connections or the pipeline depth changes between attempts.
use super::{Database, SavedPrefix};
use rusqlite::{params, Connection, OpenFlags, OptionalExtension};
use std::collections::HashMap;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use streamarr_downloader_common::database::lock;
use uuid::Uuid;

pub type Index = HashMap<String, HashMap<usize, u64>>;

pub(super) struct Parts {
    conn: Mutex<Connection>,
    // Queue on the async runtime instead of parking a blocking thread for
    // each NNTP connection while SQLite serializes the article writes.
    io: tokio::sync::Semaphore,
    warned: AtomicBool,
}

impl Parts {
    pub(super) fn open(path: &Path, jobs: &Connection) -> rusqlite::Result<Self> {
        let conn = if path == Path::new(":memory:") {
            Connection::open_in_memory()?
        } else {
            let mut file = path.as_os_str().to_owned();
            file.push(".parts");
            // The cache holds decoded media. Create it privately even when
            // the service inherits a permissive umask. SQLite derives the
            // permissions for the WAL and shared-memory files from this file.
            let path = Path::new(&file);
            if !path.exists() {
                std::fs::OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .mode(0o600)
                    .open(path)
                    .map_err(|_| rusqlite::Error::InvalidPath(path.to_owned()))?;
            }
            Connection::open_with_flags(
                path,
                OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NOFOLLOW,
            )?
        };
        // At most 1 GiB across all active and paused downloads. Reuse freed
        // pages. This cache can always be rebuilt from the NZB.
        conn.execute_batch(
            "PRAGMA page_size=4096;
             PRAGMA max_page_count=262144;
             PRAGMA journal_mode=WAL;
             PRAGMA synchronous=NORMAL;
             PRAGMA wal_autocheckpoint=4096;
             PRAGMA cache_size=-8192;
             PRAGMA secure_delete=FAST;
             CREATE TABLE IF NOT EXISTS part (
               job TEXT NOT NULL, name TEXT NOT NULL, idx INTEGER NOT NULL,
               crc INTEGER NOT NULL, body BLOB NOT NULL,
               PRIMARY KEY(job,name,idx)
             );",
        )?;
        let ids = conn
            .prepare("SELECT DISTINCT job FROM part")?
            .query_map([], |row| row.get::<_, String>(0))?
            .collect::<Result<Vec<_>, _>>()?;
        for id in ids {
            let live = jobs.query_row(
                "SELECT EXISTS(SELECT 1 FROM jobs WHERE id=? AND status IN ('queued','downloading','paused'))",
                [&id], |r| r.get::<_, bool>(0))?;
            if !live {
                conn.execute("DELETE FROM part WHERE job=?", [&id])?;
            }
        }
        Ok(Self {
            conn: Mutex::new(conn),
            io: tokio::sync::Semaphore::new(1),
            warned: AtomicBool::new(false),
        })
    }

    pub(super) fn purge(&self, id: Uuid, prefix: Option<(&str, usize)>) -> rusqlite::Result<()> {
        let conn = lock(&self.conn)?;
        if let Some((name, count)) = prefix {
            conn.execute(
                "DELETE FROM part WHERE job=? AND name=? AND idx<?",
                params![id.to_string(), name, count as i64],
            )?;
        } else {
            conn.execute("DELETE FROM part WHERE job=?", [id.to_string()])?;
            if !conn.query_row("SELECT EXISTS(SELECT 1 FROM part)", [], |r| {
                r.get::<_, bool>(0)
            })? {
                // Return the space to the host once the last job finishes.
                conn.execute_batch("VACUUM; PRAGMA wal_checkpoint(TRUNCATE);")?;
            }
        }
        Ok(())
    }
}

impl Database {
    pub fn pending_parts(
        &self,
        id: Uuid,
        prefixes: &HashMap<String, SavedPrefix>,
    ) -> rusqlite::Result<Index> {
        let mut index = Index::new();
        let Some(parts) = &self.parts else {
            return Ok(index);
        };
        let conn = lock(&parts.conn)?;
        let mut stmt = conn.prepare("SELECT name,idx,length(body) FROM part WHERE job=?")?;
        let mut rows = stmt.query([id.to_string()])?;
        while let Some(row) = rows.next()? {
            let name: String = row.get(0)?;
            let idx = row.get::<_, u32>(1)? as usize;
            // A crash between committing a prefix and deleting its parts is safe.
            if prefixes.get(&name).is_none_or(|p| idx >= p.segments) {
                index
                    .entry(name)
                    .or_default()
                    .insert(idx, u64::from(row.get::<_, u32>(2)?));
            }
        }
        Ok(index)
    }

    pub async fn read_part(self: &Arc<Self>, id: Uuid, name: &str, idx: usize) -> Option<Vec<u8>> {
        let _slot = self.parts.as_ref()?.io.acquire().await.ok()?;
        let db = self.clone();
        let name = name.to_owned();
        tokio::task::spawn_blocking(move || {
            let conn = lock(&db.parts.as_ref()?.conn).ok()?;
            let (crc, data): (u32, Vec<u8>) = conn
                .query_row(
                    "SELECT crc,body FROM part WHERE job=? AND name=? AND idx=?",
                    params![id.to_string(), name, idx as i64],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .ok()?;
            if crc32fast::hash(&data) != crc {
                let _ = conn.execute(
                    "DELETE FROM part WHERE job=? AND name=? AND idx=?",
                    params![id.to_string(), name, idx as i64],
                );
                return None;
            }
            Some(data)
        })
        .await
        .ok()
        .flatten()
    }

    pub async fn save_part(
        self: &Arc<Self>,
        id: Uuid,
        name: &str,
        idx: usize,
        data: Vec<u8>,
    ) -> (Vec<u8>, bool) {
        let Some(parts) = &self.parts else {
            return (data, false);
        };
        let _slot = parts
            .io
            .acquire()
            .await
            .expect("article cache never closes");
        let db = self.clone();
        let name = name.to_owned();
        tokio::task::spawn_blocking(move || {
            let saved = db
                .write_part(id, &name, idx, &data)
                .unwrap_or_else(|error| {
                    if db
                        .parts
                        .as_ref()
                        .is_some_and(|p| !p.warned.swap(true, Ordering::Relaxed))
                    {
                        tracing::warn!(%error, "Cannot cache articles, keeping file checkpoints");
                    }
                    false
                });
            (data, saved)
        })
        .await
        .expect("article storage task panicked")
    }

    fn write_part(&self, id: Uuid, name: &str, idx: usize, data: &[u8]) -> rusqlite::Result<bool> {
        let Some(parts) = &self.parts else {
            return Ok(false);
        };
        let conn = lock(&parts.conn)?;
        // A disposable cache must not crowd out queue, pause or VPN writes.
        if let Some(path) = conn.path().filter(|s| !s.is_empty()) {
            let room = rustix::fs::statvfs(path).is_ok_and(|stat| {
                let available = stat.f_bavail.saturating_mul(stat.f_frsize);
                available > (64 << 20) + 2 * data.len() as u64
            });
            if !room {
                return Ok(false);
            }
        }
        // A cancelled async task can leave a blocking write behind. Check the
        // main DB under the cache lock so terminal cleanup always wins.
        let job = id.to_string();
        let live = lock(&self.conn)?
            .query_row(
                "SELECT 1 FROM jobs WHERE id=? AND status IN ('queued','downloading','paused')
             AND NOT EXISTS(SELECT 1 FROM file_prefix WHERE job=jobs.id AND name=? AND segments>?)",
                params![job, name, idx as i64],
                |_| Ok(()),
            )
            .optional()?;
        if live.is_some() {
            conn.execute(
                "INSERT OR REPLACE INTO part(job,name,idx,crc,body) VALUES(?,?,?,?,?)",
                params![job, name, idx as i64, crc32fast::hash(data), data],
            )?;
        }
        Ok(live.is_some())
    }
}
