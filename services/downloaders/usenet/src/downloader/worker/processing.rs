//! A job holds its transfer slot through any PAR2 downloads. Only one job
//! can give that slot back early and continue locally. A fast connection
//! cannot fill the disk with an unbounded queue of finished archives.
use super::{DownloadWorker, JobStatus};
use crate::downloader::{archive, storage::Reservation};
use crate::models::processing::{Phase, Processing};
use std::io;
use std::path::Path;
use std::sync::Arc;
use streamarr_downloader_common::queue::Slot;
use tokio::sync::{Mutex, MutexGuard};
use tokio::task::JoinSet;

#[derive(Clone, Default)]
pub(super) struct Postprocessing {
    finishing: Arc<Mutex<()>>,
    // Speculative direct unpack can start before the last article. It must
    // never take the finishing permit while waiting on a preemptible transfer.
    pub(super) reader: Arc<Mutex<()>>,
}

pub(super) struct Stage<'a> {
    pub slot: Slot,
    pub directory: &'a Path,
    pub destination: &'a Path,
    pub password: Option<&'a str>,
    pub split: Option<&'a archive::Split7z<'a>>,
    pub space: &'a mut Reservation,
    pub output: u64,
    pub direct: &'a mut JoinSet<bool>,
    pub progress: &'a Processing,
}

impl DownloadWorker {
    /// Hold the finishing permit through publication. Only release the
    /// transfer slot once the validated output size is reserved. A direct
    /// reader may already be streaming when we receive the last article.
    pub(super) async fn stage_files(
        &self,
        stage: Stage<'_>,
    ) -> Option<(MutexGuard<'_, ()>, io::Result<bool>)> {
        let Stage {
            slot,
            directory,
            destination,
            password,
            split,
            space,
            output,
            direct,
            progress,
        } = stage;
        let id = slot.job_id;
        let lane = &self.postprocessing;
        let stage = async {
            let finishing = match lane.finishing.try_lock() {
                Ok(permit) => permit,
                Err(_) => {
                    progress.set(Phase::Waiting);
                    lane.finishing.lock().await
                }
            };
            self.service.control.wait_if_paused().await;
            if !self
                .jobs
                .read()
                .await
                .get(&id)
                .is_some_and(|job| job.status == JobStatus::Downloading)
            {
                return None;
            }

            let prepare = async {
                let ready = matches!(direct.join_next().await, Some(Ok(true)));
                space
                    .check(directory, destination, 0, if ready { 0 } else { output })
                    .await?;
                let _reader = lane.reader.lock().await;
                archive::prepare(
                    directory,
                    destination,
                    space,
                    password,
                    ready,
                    progress,
                    split,
                )
                .await
            };
            tokio::pin!(prepare);
            let result = tokio::select! {
                _ = progress.extracting() => {
                    drop(slot);
                    prepare.await
                }
                // Files without an archive only need the final move.
                ready = &mut prepare => ready,
            };
            self.service.control.wait_if_paused().await;
            let jobs = self.jobs.read().await;
            let job = jobs.get(&id)?;
            if job.status != JobStatus::Downloading {
                return None;
            }
            progress.set(Phase::Finalizing);
            Some((finishing, result))
        };
        // Dropping the preparation future closes the private staging writer
        // and kills its archive reader. The caller also joins any direct reader.
        tokio::select! {
            biased;
            _ = progress.interrupted() => None,
            result = stage => result,
        }
    }
}
