//! Only our generated UUID and a fixed basename ever reach the file system.
use crate::{
    jobs::{self, Job},
    provider::{self, Failure, Kind, RETRY},
    Service,
};
use ring::digest::{Context, SHA256};
use std::{
    fs::{self, File, OpenOptions},
    io::Read,
    os::{fd::AsRawFd, unix::fs::OpenOptionsExt},
    path::{Path, PathBuf},
    time::{Duration, Instant},
};
use streamarr_downloader_common::{database, destination};
use tokio::{io::AsyncWriteExt, time::timeout};
use uuid::Uuid;

pub struct Staging {
    dir: File,
    path: PathBuf,
    target: PathBuf,
    pub checksum: [u8; 32],
}

impl Drop for Staging {
    fn drop(&mut self) {
        // No recursive cleanup or user-controlled paths, even on cancellation.
        let _ = fs::remove_file(&self.path);
    }
}

impl Staging {
    fn locate(root: &Path, id: Uuid, kind: Kind) -> std::io::Result<Self> {
        let directory = destination::resolve(root, None, Some(&id.to_string()))
            .map_err(|_| std::io::ErrorKind::PermissionDenied)?;
        match fs::create_dir(&directory) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
            Err(e) => return Err(e),
        }
        let dir = OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_DIRECTORY | libc::O_NOFOLLOW)
            .open(directory)?;
        let folder = PathBuf::from(format!("/proc/self/fd/{}", dir.as_raw_fd()));
        let target = folder.join(kind.file());
        let path = folder.join(".part");
        Ok(Self {
            dir,
            path,
            target,
            checksum: [0; 32],
        })
    }

    fn open(root: &Path, id: Uuid, kind: Kind) -> std::io::Result<(Self, tokio::fs::File)> {
        let stage = Self::locate(root, id, kind)?;
        // A crash may leave this exact job's unfinished file. An existing
        // final file is never overwritten or treated as reviewed input.
        if stage.target.try_exists()? {
            return Err(std::io::ErrorKind::AlreadyExists.into());
        }
        match fs::remove_file(&stage.path) {
            Ok(()) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(e),
        }
        let file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o640)
            .custom_flags(libc::O_NOFOLLOW)
            .open(&stage.path)?;
        Ok((stage, tokio::fs::File::from_std(file)))
    }

    pub fn publish(&self) -> std::io::Result<()> {
        fs::hard_link(&self.path, &self.target)?;
        self.dir.sync_all()
    }
}

pub fn recover(root: &Path, job: &Job, seal: &[u8]) -> bool {
    fn verified(root: &Path, job: &Job, seal: &[u8]) -> std::io::Result<bool> {
        let stage = Staging::locate(root, job.id, job.kind())?;
        let mut file = OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(&stage.target)?;
        let info = file.metadata()?;
        if !info.is_file()
            || job.total_bytes == 0
            || info.len() != job.total_bytes
            || job.total_bytes != job.downloaded_bytes
        {
            return Ok(false);
        }
        let mut digest = Context::new(&SHA256);
        let mut buffer = [0; 65536];
        let mut remaining = job.total_bytes;
        while remaining > 0 {
            let count = file.read(&mut buffer)?;
            if count == 0 || count as u64 > remaining {
                return Ok(false);
            }
            remaining -= count as u64;
            digest.update(&buffer[..count]);
        }
        Ok(digest.finish().as_ref() == seal)
    }
    verified(root, job, seal).unwrap_or(false)
}

fn update(s: &Service, id: Uuid, done: u64, total: u64, speed: u64) -> Result<(), Failure> {
    let db = database::lock(&s.db).map_err(|_| Failure::Storage)?;
    if jobs::progress(&db, id, done, total, speed).map_err(|_| Failure::Storage)? != 1 {
        return Err(Failure::Cancelled);
    }
    Ok(())
}

pub async fn acquire(s: &Service, job: &Job) -> Result<Staging, Failure> {
    // Metadata and workers must acquire these in the same order. A waiting
    // VPN writer could otherwise prevent either side from making progress.
    let slot = s.capacity.acquire().await.map_err(|_| Failure::Storage)?;
    let lease = s.downloader.network.acquire().await;
    let candidate = provider::inspect(&job.selection.source, &lease).await?;
    drop(slot);
    if candidate.metadata.fingerprint() != job.selection.fingerprint {
        return Err(Failure::Changed);
    }
    let (mut response, total) = candidate.stream(&lease).await?;
    let mut digest = Context::new(&SHA256);
    let (mut partial, mut file) =
        Staging::open(&s.root, job.id, job.kind()).map_err(|_| Failure::Storage)?;
    let mut done = 0;
    let mut previous = 0;
    let mut since = Instant::now();
    let mut header = Vec::new();
    update(s, job.id, 0, total, 0)?;
    while let Some(chunk) = timeout(Duration::from_secs(30), response.chunk())
        .await
        .map_err(|_| RETRY)?
        .map_err(|_| RETRY)?
    {
        if done + chunk.len() as u64 > total {
            return Err(Failure::Unsupported);
        }
        header.extend_from_slice(&chunk[..(12 - header.len()).min(chunk.len())]);
        s.downloader.control.throttle(chunk.len() as u64).await;
        file.write_all(&chunk).await.map_err(|_| Failure::Storage)?;
        digest.update(&chunk);
        done += chunk.len() as u64;
        let elapsed = since.elapsed();
        if elapsed >= Duration::from_secs(1) {
            let speed = ((done - previous) as f64 / elapsed.as_secs_f64()) as u64;
            update(s, job.id, done, total, speed)?;
            since = Instant::now();
            previous = done;
        }
    }
    if done != total {
        return Err(RETRY);
    }
    if header.get(4..8) != Some(b"ftyp") {
        return Err(Failure::Unsupported);
    }
    file.flush().await.map_err(|_| Failure::Storage)?;
    file.sync_all().await.map_err(|_| Failure::Storage)?;
    update(s, job.id, done, total, 0)?;
    partial.checksum.copy_from_slice(digest.finish().as_ref());
    Ok(partial)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;
    #[tokio::test]
    async fn cancellation_discards_only_its_own_staging_file() {
        let root = tempfile::tempdir().unwrap();
        let other = tempfile::tempdir().unwrap();
        let id = Uuid::new_v4();
        let directory = root.path().join(id.to_string());
        symlink(other.path(), &directory).unwrap();
        assert!(Staging::open(root.path(), id, Kind::Audio).is_err());
        fs::remove_file(&directory).unwrap();
        let (stage, mut f) = Staging::open(root.path(), id, Kind::Audio).unwrap();
        f.write_all(b"unfinished").await.unwrap();
        f.flush().await.unwrap();
        drop(f);
        drop(stage);
        assert_eq!(directory.read_dir().unwrap().count(), 0);
        let (stage, mut f) = Staging::open(root.path(), id, Kind::Trailer).unwrap();
        f.write_all(b"verified").await.unwrap();
        f.flush().await.unwrap();
        stage.publish().unwrap();
        drop(stage);
        assert!(Staging::open(root.path(), id, Kind::Trailer).is_err());
        assert_eq!(
            fs::read(directory.join("trailer.mp4")).unwrap(),
            b"verified"
        );
        assert_eq!(other.path().read_dir().unwrap().count(), 0);
    }
}
