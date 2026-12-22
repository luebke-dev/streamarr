//! Binary results use a private file on the same storage as HLS. In particular,
//! album art and file metadata must not pass through container logs.
use super::{Capture, LOG_BYTES};
use axum::http::StatusCode;
use std::{
    fs::File,
    io::{self, SeekFrom},
    os::unix::fs::OpenOptionsExt,
    path::{Path, PathBuf},
};
use tokio::io::{AsyncReadExt, AsyncSeekExt};

const MAX_BYTES: u64 = 8 * 1024 * 1024;

pub(super) struct Output {
    file: File,
    path: PathBuf,
}

impl Output {
    pub fn create(id: &str) -> io::Result<Self> {
        Self::at(Path::new("/temp"), id)
    }

    fn at(root: &Path, id: &str) -> io::Result<Self> {
        let path = root.join(format!(".runner-{id}.result"));
        let file = File::options()
            .read(true)
            .write(true)
            .create_new(true)
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW)
            .open(&path)?;
        let result = Self { file, path };
        result.file.try_lock_shared()?;
        if unsafe { libc::geteuid() } == 0 {
            use std::os::fd::AsRawFd;
            if unsafe { libc::fchown(result.file.as_raw_fd(), 1001, 1001) } != 0 {
                return Err(io::Error::last_os_error());
            }
        }
        Ok(result)
    }

    pub async fn read(&self, capture: Capture) -> Result<Vec<u8>, StatusCode> {
        let mut reader =
            tokio::fs::File::from_std(self.file.try_clone().map_err(super::unavailable)?);
        let len = reader.metadata().await.map_err(super::unavailable)?.len();
        let start = match capture {
            Capture::Log => len.saturating_sub(LOG_BYTES as u64),
            _ if len > MAX_BYTES => return Err(StatusCode::UNPROCESSABLE_ENTITY),
            _ => 0,
        };
        reader
            .seek(SeekFrom::Start(start))
            .await
            .map_err(super::unavailable)?;
        let mut bytes = Vec::new();
        reader
            .take(len - start)
            .read_to_end(&mut bytes)
            .await
            .map_err(super::unavailable)?;
        Ok(bytes)
    }
}

impl Drop for Output {
    fn drop(&mut self) {
        if super::super::jobs::same_file(&self.file, &self.path) {
            let _ = std::fs::remove_file(&self.path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn binary_and_diagnostic_outputs_are_bounded_and_unlinked() {
        let id = uuid::Uuid::new_v4().simple().to_string();
        let output = Output::at(&std::env::temp_dir(), &id).unwrap();
        let path = output.path.clone();
        let data = [0xff, 0, 0x80, b'\n'];
        std::os::unix::fs::FileExt::write_all_at(&output.file, &data, 0).unwrap();
        assert_eq!(output.read(Capture::Stdout).await.unwrap(), data);
        output.file.set_len(MAX_BYTES + 1).unwrap();
        assert_eq!(
            output.read(Capture::Stderr).await,
            Err(StatusCode::UNPROCESSABLE_ENTITY)
        );
        assert_eq!(output.read(Capture::Log).await.unwrap().len(), LOG_BYTES);
        drop(output);
        assert!(!path.exists());
    }
}
