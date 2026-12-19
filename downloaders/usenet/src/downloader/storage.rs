//! Coordinate concurrent jobs sharing a filesystem, including separate staging mounts.
use std::{
    collections::HashMap,
    io,
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::Duration,
};
use uuid::Uuid;

type Claims = Arc<Mutex<HashMap<(Uuid, u64), u64>>>;

#[derive(Clone, Default)]
pub(super) struct Space(Claims);

pub(super) struct Reservation {
    claims: Claims,
    job: Uuid,
    mounts: Vec<(PathBuf, u64)>,
}

pub(super) fn transient(e: &io::Error) -> bool {
    matches!(
        e.raw_os_error(),
        Some(5 | 6 | 19 | 32 | 64 | 67 | 100 | 101 | 103 | 104 | 107 | 110 | 112 | 113 | 116 | 121)
    ) || matches!(
        e.kind(),
        io::ErrorKind::TimedOut | io::ErrorKind::ConnectionReset | io::ErrorKind::NotConnected
    )
}

pub(super) async fn backoff(e: &io::Error, attempt: u32) -> bool {
    if attempt >= 6 || !transient(e) {
        return false;
    }
    tracing::warn!("Storage unavailable, retrying in {}s", 1 << attempt);
    tokio::time::sleep(Duration::from_secs(1 << attempt)).await;
    true
}

fn capacity(path: &Path) -> io::Result<(u64, u64, u64)> {
    let dev = std::fs::metadata(path)?.dev();
    let v = rustix::fs::statvfs(path)?;
    Ok((
        dev,
        v.f_bavail.saturating_mul(v.f_frsize),
        v.f_blocks.saturating_mul(v.f_frsize),
    ))
}

impl Space {
    pub fn job(&self, job: Uuid) -> Reservation {
        Reservation {
            claims: self.0.clone(),
            job,
            mounts: Vec::new(),
        }
    }
}
impl Reservation {
    pub async fn check(
        &mut self,
        temp: &Path,
        dest: &Path,
        input: u64,
        output: u64,
    ) -> io::Result<()> {
        for attempt in 0.. {
            let paths = [temp.to_owned(), dest.to_owned()];
            let result = tokio::task::spawn_blocking(move || {
                Ok([capacity(&paths[0])?, capacity(&paths[1])?])
            })
            .await
            .map_err(io::Error::other)?;
            match result {
                Ok([a, b]) => {
                    let mounts = vec![(temp.to_owned(), a.0), (dest.to_owned(), b.0)];
                    if !self.mounts.is_empty() && self.mounts != mounts {
                        return Err(io::Error::from_raw_os_error(116));
                    }
                    self.mounts = mounts;
                    return self.reserve(a, b, input, output);
                }
                Err(e) => {
                    if !backoff(&e, attempt).await {
                        return Err(e);
                    }
                }
            }
        }
        unreachable!()
    }

    fn reserve(
        &self,
        a: (u64, u64, u64),
        b: (u64, u64, u64),
        input: u64,
        output: u64,
    ) -> io::Result<()> {
        // Extraction happens in staging. Moving across devices requires a second copy.
        let mut claims = self.claims.lock().unwrap();
        let mut requests = vec![(a, input.saturating_add(output))];
        if b.0 != a.0 {
            // Rechecking staging after download must retain the destination claim until move.
            let prior = claims.get(&(self.job, b.0)).copied().unwrap_or_default();
            requests.push((b, prior.max(output).max(input)))
        }
        for &((dev, free, total), size) in &requests {
            let others = claims
                .iter()
                .filter(|((job, d), _)| *job != self.job && *d == dev)
                .fold(0u64, |sum, (_, n)| sum.saturating_add(*n));
            let reserve = (total / 20).min(10 << 30);
            if free.saturating_sub(reserve).saturating_sub(others) < size || free < reserve {
                return Err(io::Error::from_raw_os_error(28));
            }
        }
        for ((dev, _, _), size) in requests {
            claims.insert((self.job, dev), size);
        }
        Ok(())
    }
}
impl Drop for Reservation {
    fn drop(&mut self) {
        self.claims
            .lock()
            .unwrap()
            .retain(|(job, _), _| *job != self.job);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn concurrent_jobs_and_cross_device_extraction() {
        let pool = Space::default();
        let fs = (1, 1000, 1000);
        let other = (2, 200, 1000);
        let a = pool.job(Uuid::new_v4());
        let b = pool.job(Uuid::new_v4());
        a.reserve(fs, fs, 400, 400).unwrap();
        assert_eq!(
            b.reserve(fs, fs, 100, 100).unwrap_err().raw_os_error(),
            Some(28)
        );
        drop(a);
        b.reserve(fs, fs, 100, 100).unwrap();
        assert!(b.reserve(fs, other, 50, 175).is_err());
        assert!(b.reserve(fs, fs, 0, 951).is_err());
        b.reserve(fs, other, 120, 0).unwrap();
        b.reserve(fs, other, 0, 0).unwrap();
        let c = pool.job(Uuid::new_v4());
        assert!(c.reserve(fs, other, 40, 0).is_err());
        drop(b);
        c.reserve(fs, other, 40, 0).unwrap();
    }
    #[tokio::test]
    async fn short_outage_retries_but_quota_and_permissions_fail_fast() {
        let stale = io::Error::from_raw_os_error(116);
        assert!(backoff(&stale, 0).await);
        assert!(!backoff(&stale, 6).await);
        for code in [13, 28, 122] {
            assert!(!backoff(&io::Error::from_raw_os_error(code), 0).await);
        }
        let pool = Space::default();
        let mut lease = pool.job(Uuid::new_v4());
        let tmp = std::env::temp_dir();
        lease.check(&tmp, &tmp, 1, 1).await.unwrap();
        lease.mounts[0].1 += 1;
        assert_eq!(
            lease
                .check(&tmp, &tmp, 1, 1)
                .await
                .unwrap_err()
                .raw_os_error(),
            Some(116)
        );
    }
}
