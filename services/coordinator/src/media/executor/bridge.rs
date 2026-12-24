//! Only declarative media recipes cross the Docker control socket. The
//! broker independently resolves the source, image, GPU and arguments.
use super::{docker::DockerJobs, files, Backend, Plan, Source, Work};
use crate::runtime::control::{assigned_gpu, Client};
use anyhow::{ensure, Context, Result};
use async_trait::async_trait;
use bollard::{models::ContainerInspectResponse, Docker};
use serde::{Deserialize, Serialize};
use std::os::unix::fs::MetadataExt;
use tokio::sync::oneshot;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct JobRequest {
    id: String,
    image: String,
    source: Option<(String, u64)>,
    gpu: Option<(String, String)>,
    plan: Plan,
}

impl JobRequest {
    fn resolve(self, runner: &str) -> Result<Work> {
        ensure!(files::cache_id(&self.id), "Invalid job identifier");
        let source = if let Some((path, inode)) = self.source {
            let input =
                Source::open(path).map_err(|_| anyhow::anyhow!("Inaccessible media input"))?;
            ensure!(input.file.metadata()?.ino() == inode, "Media input changed");
            Some(input)
        } else {
            None
        };
        let gpu = if let Some((id, engine)) = self.gpu {
            let mut card = assigned_gpu(Some(&id))?.context("Missing media device")?;
            ensure!(card.select_engine(&engine), "Unavailable encoder");
            Some(card)
        } else {
            None
        };
        let mut work = Work::new(self.plan, source, gpu, Some(&self.image))
            .map_err(|_| anyhow::anyhow!("Invalid media plan"))?;
        work.id = self.id;
        if let Some(key) = work.plan.writer() {
            work.witness = format!("/temp/.runner-{key}.writer");
        }
        if work.command[0] == "fpcalc" {
            work.image = runner.into();
        }
        Ok(work)
    }
}

#[async_trait]
impl Backend for Client {
    async fn run(&self, work: &Work, ready: Option<oneshot::Sender<()>>) -> Result<bool> {
        let job = JobRequest {
            id: work.id.clone(),
            image: work.image.clone(),
            source: match &work.source {
                Some(input) => Some((input.path.clone(), input.file.metadata()?.ino())),
                None => None,
            },
            gpu: work.gpu.as_ref().map(|g| (g.id.clone(), g.engine().into())),
            plan: work.plan.clone(),
        };
        self.media(job, ready).await
    }

    async fn remove(&self, name: &str) -> Result<()> {
        self.remove_media(name).await
    }
}

pub(crate) struct MediaHost {
    jobs: DockerJobs,
    image: String,
}

impl MediaHost {
    pub(crate) async fn discover(
        docker: Docker,
        info: &ContainerInspectResponse,
        owner: String,
    ) -> Result<Self> {
        let image = info.image.clone().context("Missing trusted runner image")?;
        let jobs = DockerJobs::discover(docker, info, owner).await?;
        Ok(Self { jobs, image })
    }

    pub(crate) async fn run(
        &self,
        job: JobRequest,
        ready: oneshot::Sender<()>,
        cancel: oneshot::Receiver<()>,
    ) -> Result<bool> {
        let image = self.image.clone();
        let work = tokio::task::spawn_blocking(move || job.resolve(&image)).await??;
        self.jobs.run(&work, ready, cancel).await
    }

    pub(crate) async fn remove(&self, name: &str) -> Result<()> {
        self.jobs.remove(name).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn broker_uses_fixed_recipes_and_rejects_untrusted_metadata() {
        let job = || JobRequest {
            id: "1".repeat(32),
            image: super::super::DEFAULT_IMAGE.into(),
            source: None,
            gpu: None,
            plan: Plan::Encoders,
        };
        let mut value = serde_json::to_value(job()).unwrap();
        value["command"] = serde_json::json!([]);
        assert!(serde_json::from_value::<JobRequest>(value).is_err());
        let plan = job().resolve("trusted").unwrap();
        assert_eq!(plan.command, ["ffmpeg", "-hide_banner", "-encoders"]);
        assert!(JobRequest {
            image: "other:latest".into(),
            ..job()
        }
        .resolve("trusted")
        .is_err());
        assert!(JobRequest {
            id: "invalid".into(),
            ..job()
        }
        .resolve("trusted")
        .is_err());
        assert!(JobRequest {
            plan: Plan::Sprites {
                key: "invalid".into()
            },
            ..job()
        }
        .resolve("trusted")
        .is_err());
    }
}
