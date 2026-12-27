//! A job ID pins immutable NZB contents. Only commit contiguous, flushed batches.
use crate::db::{Database, SavedPrefix};
use std::{io, path::Path};
use tokio::{
    fs::{File, OpenOptions},
    io::{AsyncReadExt, AsyncWriteExt},
};
use uuid::Uuid;

#[derive(Default)]
pub(super) struct Prefix {
    pub segments: usize,
    pub bytes: u64,
    hash: crc32fast::Hasher,
    file: Option<File>,
}

impl Prefix {
    pub async fn restore(
        saved: Option<SavedPrefix>,
        path: &Path,
        count: usize,
    ) -> io::Result<Self> {
        let Some(SavedPrefix {
            segments,
            bytes,
            crc,
        }) = saved
        else {
            return Ok(Self::default());
        };
        if segments == 0 || segments > count || bytes == 0 {
            return Ok(Self::default());
        }
        let mut prefix = Self {
            segments,
            bytes,
            ..Self::default()
        };
        match prefix.reopen(path, crc).await {
            Ok(()) => Ok(prefix),
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::NotFound
                        | io::ErrorKind::UnexpectedEof
                        | io::ErrorKind::InvalidData
                ) =>
            {
                Ok(Self::default())
            }
            Err(e) => Err(e),
        }
    }

    async fn reopen(&mut self, path: &Path, crc: u32) -> io::Result<()> {
        let mut file = OpenOptions::new()
            .read(true)
            .write(true)
            .custom_flags(rustix::fs::OFlags::NOFOLLOW.bits() as i32)
            .open(path)
            .await?;
        let mut hash = crc32fast::Hasher::new();
        let mut buf = vec![0; 256 * 1024];
        let mut remaining = self.bytes;
        while remaining > 0 {
            let n = remaining.min(buf.len() as u64) as usize;
            file.read_exact(&mut buf[..n]).await?;
            hash.update(&buf[..n]);
            remaining -= n as u64;
        }
        if hash.clone().finalize() != crc {
            return Err(io::ErrorKind::InvalidData.into());
        }
        if file.metadata().await?.len() != self.bytes {
            file.set_len(self.bytes).await?;
        }
        self.hash = hash;
        self.file = Some(file);
        Ok(())
    }

    pub async fn append(&mut self, path: &Path, data: &[u8]) -> io::Result<()> {
        if self.file.is_none() {
            if self.bytes == 0 {
                self.file = Some(
                    OpenOptions::new()
                        .write(true)
                        .create(true)
                        .truncate(true)
                        .custom_flags(rustix::fs::OFlags::NOFOLLOW.bits() as i32)
                        .open(path)
                        .await?,
                );
            } else {
                self.reopen(path, self.hash.clone().finalize()).await?;
            }
        }
        let f = self.file.as_mut().unwrap();
        if let Err(e) = async {
            f.write_all(data).await?;
            f.flush().await
        }
        .await
        {
            self.file = None;
            return Err(e);
        }
        self.hash.update(data);
        self.bytes += data.len() as u64;
        self.segments += 1;
        Ok(())
    }

    pub async fn commit(&mut self, db: &Database, job: Uuid, path: &Path) -> io::Result<()> {
        if self.file.is_none() && self.bytes > 0 {
            self.reopen(path, self.hash.clone().finalize()).await?;
        }
        if let Some(file) = &self.file {
            if let Err(e) = file.sync_data().await {
                self.file = None;
                return Err(e);
            }
            db.save_prefix(
                job,
                name(path)?,
                self.segments,
                self.bytes,
                self.hash.clone().finalize(),
            )
            .map_err(io::Error::other)?;
        }
        Ok(())
    }
}

fn name(path: &Path) -> io::Result<&str> {
    path.file_name()
        .and_then(|s| s.to_str())
        .ok_or_else(|| io::ErrorKind::InvalidInput.into())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn restore_discards_uncommitted_tail_and_rejects_bad_data() {
        let job = Uuid::new_v4();
        let dir = std::env::temp_dir().join(job.to_string());
        std::fs::create_dir(&dir).unwrap();
        let db = Database::open(&dir.join("jobs.db")).unwrap();
        let file = dir.join("test.bin");
        let mut p = Prefix::default();
        p.append(&file, b"abcd").await.unwrap();
        p.commit(&db, job, &file).await.unwrap();
        p.append(&file, b"incomplete").await.unwrap();
        drop(p);
        let saved = || db.prefixes(job).unwrap().remove("test.bin");
        let mut p = Prefix::restore(saved(), &file, 3).await.unwrap();
        assert_eq!((p.bytes, p.segments), (4, 1));
        assert_eq!(std::fs::read(&file).unwrap(), b"abcd");
        p.file = None; // Reopen after losing the handle to the share.
        p.append(&file, b"ef").await.unwrap();
        p.commit(&db, job, &file).await.unwrap();
        drop(p);
        assert_eq!(std::fs::read(&file).unwrap(), b"abcdef");
        std::fs::write(&file, b"abcxxx").unwrap();
        assert_eq!(
            Prefix::restore(saved(), &file, 3).await.unwrap().segments,
            0
        );
        std::fs::write(&file, b"ab").unwrap();
        assert_eq!(
            Prefix::restore(saved(), &file, 3).await.unwrap().segments,
            0
        );
        drop(db);
        std::fs::remove_dir_all(dir).unwrap();
    }
}
