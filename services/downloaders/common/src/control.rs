//! Process-wide pause, persisted independently of per-job state. Only the
//! Usenet worker supports a rate limit.

use crate::database;
use rusqlite::Connection;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tokio::sync::{watch, Notify};

pub struct DownloadControl {
    pub(crate) db: Arc<Mutex<Connection>>,
    paused: watch::Sender<bool>,
    pub(crate) supports_rate_limit: bool,
    pause_change: Mutex<()>,
    rate_changed: Notify,
    /// Speed cap in bytes/sec; 0 = unlimited.
    limit_bps: AtomicU64,
    bucket: Mutex<TokenBucket>,
}

struct TokenBucket {
    tokens: f64,
    last: Instant,
}

impl DownloadControl {
    pub fn open(db: Arc<Mutex<Connection>>, rate: Option<u64>) -> rusqlite::Result<Self> {
        let paused = {
            let conn = database::lock(&db)?;
            conn.execute_batch(
                "CREATE TABLE IF NOT EXISTS queue_control (
                    id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL
                );
                INSERT OR IGNORE INTO queue_control VALUES(1,0);
                CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);",
            )?;
            conn.query_row("SELECT paused FROM queue_control WHERE id=1", [], |row| {
                row.get::<_, bool>(0)
            })?
        };
        Ok(Self {
            db,
            paused: watch::channel(paused).0,
            supports_rate_limit: rate.is_some(),
            pause_change: Mutex::new(()),
            rate_changed: Notify::new(),
            limit_bps: AtomicU64::new(rate.unwrap_or_default().saturating_mul(1024)),
            bucket: Mutex::new(TokenBucket {
                tokens: 0.0,
                last: Instant::now(),
            }),
        })
    }

    pub fn is_paused(&self) -> bool {
        *self.paused.borrow()
    }

    pub fn persist_pause(&self, paused: bool) -> rusqlite::Result<()> {
        let _guard = self.pause_change.lock().unwrap_or_else(|e| e.into_inner());
        // Always stop writers even if SQLite itself ran out of space.
        if paused {
            self.set_paused(true);
        }
        let conn = database::lock(&self.db)?;
        conn.execute(
            "INSERT INTO queue_control(id,paused) VALUES(1,?1)
             ON CONFLICT(id) DO UPDATE SET paused=?1 WHERE paused<>?1",
            [paused],
        )?;
        if !paused {
            self.set_paused(false);
        }
        Ok(())
    }

    pub fn set_paused(&self, paused: bool) {
        self.paused.send_if_modified(|value| {
            if *value == paused {
                return false;
            }
            *value = paused;
            true
        });
    }

    pub async fn wait_if_paused(&self) {
        if self.is_paused() {
            let _ = self.paused.subscribe().wait_for(|v| !*v).await;
        }
    }

    pub async fn wait_for_pause(&self) {
        let _ = self.paused.subscribe().wait_for(|v| *v).await;
    }

    /// KiB/s, 0 = unlimited.
    pub fn speed_limit_kbps(&self) -> u64 {
        self.limit_bps.load(Ordering::Relaxed) / 1024
    }

    pub fn set_speed_limit_kbps(&self, kbps: u64) {
        let mut bucket = self.bucket.lock().unwrap();
        let limit = kbps.saturating_mul(1024);
        if self.limit_bps.swap(limit, Ordering::AcqRel) != limit {
            bucket.tokens = 0.0;
            bucket.last = Instant::now();
            self.rate_changed.notify_waiters();
        }
    }

    /// Block long enough to keep the average throughput at or below the
    /// configured limit. No-op when unlimited. The sleep duration is computed
    /// under the lock and the lock dropped before awaiting.
    pub async fn throttle(&self, bytes: u64) {
        loop {
            let changed = self.rate_changed.notified();
            let delay = {
                let mut b = self.bucket.lock().unwrap();
                let rate = self.limit_bps.load(Ordering::Acquire) as f64;
                if rate == 0.0 {
                    return;
                }
                let now = Instant::now();
                let elapsed = now.duration_since(b.last).as_secs_f64();
                b.last = now;
                b.tokens = (b.tokens + elapsed * rate).min(rate) - bytes as f64;
                if b.tokens >= 0.0 {
                    return;
                }
                Duration::from_secs_f64(-b.tokens / rate)
            };
            tokio::select! {
                _=tokio::time::sleep(delay)=>return,
                _=changed=>continue,
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    pub(crate) fn control(path: &std::path::Path, rate: u64) -> DownloadControl {
        let db = database::open(path).unwrap();
        db.execute_batch("CREATE TABLE IF NOT EXISTS jobs(id TEXT, status TEXT);")
            .unwrap();
        DownloadControl::open(Arc::new(Mutex::new(db)), Some(rate)).unwrap()
    }

    #[test]
    fn queue_pause_survives_restart() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("jobs.db");
        for paused in [true, false] {
            let ctl = control(&path, 0);
            assert_ne!(ctl.is_paused(), paused);
            ctl.persist_pause(paused).unwrap();
            assert_eq!(ctl.is_paused(), paused);
            drop(ctl);
            assert_eq!(control(&path, 0).is_paused(), paused);
        }
    }

    #[test]
    fn failed_write_never_starts_workers() {
        let ctl = control(std::path::Path::new(":memory:"), 0);
        database::lock(&ctl.db)
            .unwrap()
            .execute_batch("PRAGMA query_only=ON;")
            .unwrap();
        assert!(ctl.persist_pause(true).is_err());
        assert!(ctl.is_paused());
        assert!(ctl.persist_pause(false).is_err());
        assert!(ctl.is_paused());
    }

    #[tokio::test]
    async fn wait_if_paused_unblocks_on_resume() {
        let ctl = std::sync::Arc::new(control(std::path::Path::new(":memory:"), 0));
        ctl.set_paused(true);
        assert!(ctl.is_paused());

        let c2 = ctl.clone();
        let waiter = tokio::spawn(async move { c2.wait_if_paused().await });

        tokio::time::sleep(Duration::from_millis(50)).await;
        assert!(!waiter.is_finished(), "should block while paused");

        ctl.set_paused(false);
        tokio::time::timeout(Duration::from_secs(1), waiter)
            .await
            .expect("did not wake on resume")
            .unwrap();
    }

    #[tokio::test]
    async fn unlimited_speed_is_a_noop() {
        let ctl = control(std::path::Path::new(":memory:"), 0);
        let t = Instant::now();
        ctl.throttle(50 * 1024 * 1024).await;
        assert!(t.elapsed() < Duration::from_millis(50));
    }

    #[tokio::test]
    async fn speed_limit_delays_to_match_rate() {
        // 1 MiB/s. Drain the ~1 MiB burst, then a 256 KiB request must be
        // delayed ~0.25 s to hold the average rate.
        let ctl = control(std::path::Path::new(":memory:"), 1024);
        ctl.throttle(1024 * 1024).await; // consumes the burst allowance
        let t = Instant::now();
        ctl.throttle(256 * 1024).await;
        let waited = t.elapsed();
        assert!(
            waited >= Duration::from_millis(200) && waited < Duration::from_millis(600),
            "expected ~0.25s throttle, got {:?}",
            waited
        );
    }

    #[tokio::test]
    async fn changing_limit_wakes_outstanding_transfers() {
        let control = std::sync::Arc::new(control(std::path::Path::new(":memory:"), 1));
        let other = control.clone();
        let transfer = tokio::spawn(async move { other.throttle(1024 * 1024).await });
        tokio::time::sleep(Duration::from_millis(25)).await;
        assert!(!transfer.is_finished());
        control.set_speed_limit_kbps(0);
        tokio::time::timeout(Duration::from_secs(1), transfer)
            .await
            .unwrap()
            .unwrap();
    }
}
