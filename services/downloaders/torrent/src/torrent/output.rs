//! Only a previously started job may reopen existing files. rqbit must be
//! allowed to recheck its pieces, never an arbitrary caller-supplied folder.
use crate::models::job::Job;
use librqbit::AddTorrentOptions;
use std::io;
use std::path::{Path, PathBuf};
use streamarr_downloader_common::destination;
use tokio::fs;

pub(super) struct Output {
    pub path: PathBuf,
    pub resume: bool,
}

impl Output {
    pub async fn prepare(root: &Path, job: &Job) -> io::Result<Self> {
        let base = destination::resolve(root, job.destination.as_deref(), None)
            .map_err(io::Error::other)?;
        let name = job.id.to_string();
        if job.started_at.is_some() && base.ends_with(&name) {
            check_files(&base).await?;
            return Ok(Self {
                path: base,
                resume: true,
            });
        }
        // The submitted destination is a parent, which may contain other jobs.
        fs::create_dir_all(&base).await?;
        let path = base.join(name);
        fs::create_dir(&path).await?;
        Ok(Self {
            path,
            resume: false,
        })
    }

    pub fn options(&self) -> AddTorrentOptions {
        AddTorrentOptions {
            output_folder: Some(self.path.to_string_lossy().into_owned()),
            overwrite: self.resume,
            ..Default::default()
        }
    }
}

async fn check_files(root: &Path) -> io::Result<()> {
    let mut pending = vec![root.to_owned()];
    while let Some(dir) = pending.pop() {
        let mut entries = fs::read_dir(dir).await?;
        while let Some(entry) = entries.next_entry().await? {
            let metadata = entry.metadata().await?;
            if metadata.is_dir() {
                pending.push(entry.path());
                continue;
            }
            if !metadata.is_file() {
                return Err(io::Error::other("Unexpected entry in torrent directory"));
            }
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                if metadata.nlink() != 1 {
                    return Err(io::Error::other("Shared file in torrent directory"));
                }
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::Utc;

    #[tokio::test]
    async fn fresh_jobs_never_reopen_existing_directories_or_links() {
        let root = std::env::temp_dir();
        let mut job = Job::new(serde_json::from_str("{}").unwrap(), "test".into(), None);
        let output = Output::prepare(&root, &job).await.unwrap();
        assert!(!output.options().overwrite);
        let base = output.path.parent().unwrap();
        assert!(Output::prepare(base, &job).await.is_err());
        job.started_at = Some(Utc::now());
        job.destination = Some(output.path.to_string_lossy().into_owned());
        assert!(
            Output::prepare(base, &job)
                .await
                .unwrap()
                .options()
                .overwrite
        );
        #[cfg(unix)]
        {
            tokio::fs::symlink(base, output.path.join("redirect"))
                .await
                .unwrap();
            assert!(Output::prepare(base, &job).await.is_err());
            fs::remove_file(output.path.join("redirect")).await.unwrap();
            fs::write(output.path.join("one"), b"fixture")
                .await
                .unwrap();
            fs::hard_link(output.path.join("one"), output.path.join("two"))
                .await
                .unwrap();
            assert!(Output::prepare(base, &job).await.is_err());
        }
        fs::remove_dir_all(output.path).await.unwrap();
    }
}
