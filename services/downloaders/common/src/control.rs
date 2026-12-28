//! Per-downloader pause and aggregate download rate, independent of job state.

use crate::database;
use rusqlite::Connection;
use std::sync::Arc;
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tokio::sync::watch;

#[derive(Clone, Copy)]
pub enum RatePolicy {
    Usenet(u64),
    Http,
    Torrent,
}

impl RatePolicy {
    fn default_kib(self) -> u64 {
        match self {
            Self::Usenet(value) => value,
            Self::Http | Self::Torrent => 0,
        }
    }

    fn accepts(self, kbps: u64) -> bool {
        // rqbit reserves one full 16 KiB block at a time, and governor
        // uses a nanosecond clock with at most 10^9 permits per second.
        kbps == 0
            || match self {
                Self::Torrent => (16..=1_000_000_000 / 1024).contains(&kbps),
                Self::Http | Self::Usenet(_) => kbps <= i64::MAX as u64 / 1024,
            }
    }
}

#[derive(Debug)]
pub enum RateError {
    UnsupportedRate,
    Storage(rusqlite::Error),
}

impl From<rusqlite::Error> for RateError {
    fn from(error: rusqlite::Error) -> Self {
        Self::Storage(error)
    }
}

pub struct DownloadControl {
    pub(crate) db: Arc<Mutex<Connection>>,
    paused: watch::Sender<bool>,
    policy: RatePolicy,
    pause_change: Mutex<()>,
    /// Kibibytes per second across all jobs of this process. Zero is unlimited.
    rate: watch::Sender<u64>,
    bucket: Mutex<TokenBucket>,
}

struct TokenBucket {
    tokens: f64,
    last: Instant,
}

impl DownloadControl {
    pub fn open(db: Arc<Mutex<Connection>>, policy: RatePolicy) -> rusqlite::Result<Self> {
        let (paused, rate) = {
            let conn = database::lock(&db)?;
            conn.execute_batch(
                "CREATE TABLE IF NOT EXISTS queue_control (
                    id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL
                );
                INSERT OR IGNORE INTO queue_control VALUES(1,0);
                CREATE TABLE IF NOT EXISTS queue_rate_limit (
                    id INTEGER PRIMARY KEY CHECK(id=1), kib_per_second INTEGER NOT NULL CHECK(kib_per_second>=0)
                );
                CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);",
            )?;
            conn.query_row(
                "SELECT paused, kib_per_second FROM queue_control LEFT JOIN queue_rate_limit USING (id) WHERE id=1",
                [],
                |row| {
                    let rate = row.get::<_, Option<i64>>(1)?;
                    Ok((row.get::<_, bool>(0)?, rate.map_or_else(||policy.default_kib(), |v| v as u64)))
                },
            )?
        };
        if !policy.accepts(rate) {
            return Err(rusqlite::Error::IntegralValueOutOfRange(1, rate as i64));
        }
        Ok(Self {
            db,
            paused: watch::channel(paused).0,
            policy,
            pause_change: Mutex::new(()),
            rate: watch::channel(rate).0,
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
        *self.rate.borrow()
    }

    pub fn rate_updates(&self) -> watch::Receiver<u64> {
        self.rate.subscribe()
    }

    pub fn persist_rate(&self, kbps: u64) -> Result<(), RateError> {
        if !self.policy.accepts(kbps) {
            return Err(RateError::UnsupportedRate);
        }
        // Keep writes serialized until the workers have been notified. An
        // explicit zero must override a nonzero bootstrap value after restart.
        let conn = database::lock(&self.db)?;
        conn.execute(
            "INSERT INTO queue_rate_limit(id,kib_per_second) VALUES(1,?1)
             ON CONFLICT(id) DO UPDATE SET kib_per_second=?1 WHERE kib_per_second<>?1",
            [kbps as i64],
        )?;
        let mut bucket = self.bucket.lock().unwrap_or_else(|e| e.into_inner());
        if self.speed_limit_kbps() != kbps {
            bucket.tokens = 0.0;
            bucket.last = Instant::now();
            self.rate.send_replace(kbps);
        }
        Ok(())
    }

    /// Block long enough to keep the average throughput at or below the
    /// configured limit. No-op when unlimited. The sleep duration is computed
    /// under the lock and the lock dropped before awaiting.
    pub async fn throttle(&self, bytes: u64) {
        if self.speed_limit_kbps() == 0 {
            return;
        }
        let mut updates = self.rate_updates();
        loop {
            let delay = {
                let mut b = self.bucket.lock().unwrap();
                let rate = (*updates.borrow_and_update() * 1024) as f64;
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
                _=updates.changed()=>continue,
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
        DownloadControl::open(Arc::new(Mutex::new(db)), RatePolicy::Usenet(rate)).unwrap()
    }

    #[test]
    fn each_queue_remembers_its_limit_including_explicit_unlimited() {
        let dir = tempfile::tempdir().unwrap();
        let one = dir.path().join("one.db");
        let two = dir.path().join("two.db");
        let a = control(&one, 123);
        let b = control(&two, 0);
        assert_eq!(a.speed_limit_kbps(), 123);
        let mut updates = a.rate_updates();
        a.persist_rate(50).unwrap();
        assert_eq!(*updates.borrow_and_update(), 50);
        b.persist_rate(30).unwrap();
        a.persist_pause(true).unwrap();
        drop((a, b));
        let a = control(&one, 123);
        assert!(a.is_paused());
        assert_eq!(a.speed_limit_kbps(), 50);
        assert_eq!(control(&two, 0).speed_limit_kbps(), 30);
        a.persist_rate(0).unwrap();
        drop(a);
        assert_eq!(control(&one, 123).speed_limit_kbps(), 0);
    }

    #[test]
    fn torrent_limits_respect_blocks_and_the_rate_clock() {
        for rate in [0, 16, 1024, 976562] {
            assert!(RatePolicy::Torrent.accepts(rate));
        }
        for rate in [1, 15, 976563, u64::MAX] {
            assert!(!RatePolicy::Torrent.accepts(rate));
        }
        assert!(RatePolicy::Usenet(0).accepts(1));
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
        control.persist_rate(0).unwrap();
        tokio::time::timeout(Duration::from_secs(1), transfer)
            .await
            .unwrap()
            .unwrap();
    }
}
