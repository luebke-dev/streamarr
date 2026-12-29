//! Run one unprivileged sibling container per media workload.
use super::Work;
use anyhow::{Context, Result};
use bollard::{
    container::{Config, CreateContainerOptions, ListContainersOptions, RemoveContainerOptions},
    errors::Error,
    models::{DeviceMapping, HostConfig, Mount, MountPointTypeEnum, MountTypeEnum},
    Docker,
};
use futures::StreamExt;
use std::{collections::HashMap, os::unix::fs::MetadataExt, path::Path};
use tokio::sync::oneshot;

const OWNER: &str = "io.streamarr.coordinator.media-owner";

pub(super) struct DockerJobs {
    docker: Docker,
    roots: Vec<Mount>,
    owner: String,
    pulling: tokio::sync::Mutex<()>,
}

impl DockerJobs {
    pub async fn discover(
        docker: Docker,
        info: &bollard::models::ContainerInspectResponse,
        owner: String,
    ) -> Result<Self> {
        let roots: Vec<_> = info
            .mounts
            .clone()
            .unwrap_or_default()
            .into_iter()
            .filter_map(|m| {
                let target = m.destination?;
                if !super::media_root(&target) {
                    return None;
                }
                let (typ, source) = match m.typ? {
                    MountPointTypeEnum::VOLUME => (MountTypeEnum::VOLUME, m.name?),
                    MountPointTypeEnum::BIND => {
                        let source = m.source?;
                        if !Path::new(&source).is_absolute() || source == "/" {
                            return None;
                        }
                        (MountTypeEnum::BIND, source)
                    }
                    _ => return None,
                };
                let read_only = super::read_only(&target);
                Some(Mount {
                    source: Some(source),
                    target: Some(target),
                    typ: Some(typ),
                    read_only: Some(read_only),
                    ..Default::default()
                })
            })
            .collect();
        anyhow::ensure!(
            roots.iter().any(|m| m.target.as_deref() == Some("/temp")),
            "Media workers require a shared /temp mount"
        );
        let filter = ListContainersOptions::<String> {
            all: true,
            filters: HashMap::from([("label".into(), vec![format!("{OWNER}={owner}")])]),
            ..Default::default()
        };
        let jobs = Self {
            docker,
            roots,
            owner,
            pulling: Default::default(),
        };
        for id in jobs
            .docker
            .list_containers(Some(filter))
            .await?
            .into_iter()
            .filter_map(|item| item.id)
        {
            jobs.remove_id(&id).await?;
        }
        Ok(jobs)
    }

    async fn ensure_image(&self, image: &str) -> Result<()> {
        if self.docker.inspect_image(image).await.is_ok() {
            return Ok(());
        }
        let _pull = self.pulling.lock().await;
        crate::runtime::docker::ensure_image(&self.docker, image, super::image_allowed(image)).await
    }

    fn config(&self, work: &Work) -> Result<Config<String>> {
        // Only re-use trusted root mounts from our own container. Input paths
        // never appear in a Docker bind source, including after a symlink swap.
        let selected = work.mounts(self.roots.iter().filter_map(|m| m.target.as_deref()))?;
        let mounts: Vec<_> = self
            .roots
            .iter()
            .filter(|mount| {
                mount
                    .target
                    .as_deref()
                    .is_some_and(|t| selected.contains(&t))
            })
            .cloned()
            .collect();
        let mut host = HostConfig {
            mounts: Some(mounts),
            network_mode: Some("none".into()),
            readonly_rootfs: Some(true),
            cap_drop: Some(vec!["ALL".into()]),
            security_opt: Some(vec!["no-new-privileges".into()]),
            tmpfs: Some(HashMap::from([(
                "/tmp".into(),
                "rw,nosuid,nodev,noexec,size=64m,mode=1777".into(),
            )])),
            pids_limit: Some(512),
            ..Default::default()
        };
        let mut env = vec!["HOME=/tmp".into(), "NVIDIA_VISIBLE_DEVICES=void".into()];
        if let Some(card) = work.gpu.as_ref() {
            if let Some(request) = card.request() {
                host.device_requests = Some(vec![request]);
                env = vec![
                    "HOME=/tmp".into(),
                    format!(
                        "NVIDIA_DRIVER_CAPABILITIES={}",
                        work.plan.nvidia_capabilities()
                    ),
                ];
            } else if let Some(node) = card.render.as_ref() {
                let gid = std::fs::metadata(node)?.gid();
                host.devices = Some(vec![DeviceMapping {
                    path_on_host: Some(node.clone()),
                    path_in_container: Some(node.clone()),
                    cgroup_permissions: Some("rw".into()),
                }]);
                host.group_add = Some(vec![gid.to_string()]);
            }
        }
        Ok(Config {
            image: Some(work.image.clone()),
            user: Some("1001:1001".into()),
            labels: Some(HashMap::from([(OWNER.into(), self.owner.clone())])),
            host_config: Some(host),
            env: Some(env),
            entrypoint: Some(vec!["/bin/bash".into()]),
            cmd: Some(work.argv()?.into_iter().skip(1).collect()),
            ..Default::default()
        })
    }
    pub(super) async fn run(
        &self,
        work: &Work,
        ready: oneshot::Sender<()>,
        mut cancel: oneshot::Receiver<()>,
    ) -> Result<bool> {
        let config = self.config(work)?;
        tokio::select! {
            result=self.ensure_image(&work.image)=>result?,
            _=&mut cancel=>return Ok(false),
        }
        let options = CreateContainerOptions {
            name: work.name(),
            platform: None,
        };
        let id = self
            .docker
            .create_container(Some(options), config)
            .await?
            .id;
        // Once create has been submitted, always collect the immutable ID
        // and clean it up, even if the caller disconnects during startup.
        let result = async {
            self.docker.start_container::<String>(&id, None).await?;
            let _ = ready.send(());
            tokio::select! {
                result=self.wait(&id)=>result,
                _=cancel=>Ok(false),
                _=tokio::time::sleep(work.timeout)=>Ok(false),
            }
        }
        .await;
        self.remove_id(&id).await?;
        result
    }

    async fn wait(&self, id: &str) -> Result<bool> {
        let mut wait = self.docker.wait_container::<String>(id, None);
        match wait.next().await.context("Missing media exit status")? {
            Ok(code) => Ok(code.status_code == 0),
            Err(Error::DockerContainerWaitError { .. }) => Ok(false),
            Err(err) => Err(err.into()),
        }
    }

    pub(super) async fn remove(&self, name: &str) -> Result<()> {
        anyhow::ensure!(
            name.strip_prefix("streamarr-media-")
                .is_some_and(super::files::cache_id),
            "Invalid media job name"
        );
        if let Some(id) =
            crate::runtime::docker::owned_id(&self.docker, name, OWNER, &self.owner).await?
        {
            self.remove_id(&id).await?;
        }
        Ok(())
    }

    async fn remove_id(&self, name: &str) -> Result<()> {
        let options = RemoveContainerOptions {
            force: true,
            v: true,
            ..Default::default()
        };
        match self.docker.remove_container(name, Some(options)).await {
            Ok(())
            | Err(Error::DockerResponseServerError {
                status_code: 404, ..
            }) => Ok(()),
            Err(err) => Err(err.into()),
        }
    }
}
