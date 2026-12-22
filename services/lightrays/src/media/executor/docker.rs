//! Run one unprivileged sibling container per media workload.
use super::{Backend, Work};
use anyhow::{Context, Result};
use async_trait::async_trait;
use bollard::{
    container::{Config, CreateContainerOptions, ListContainersOptions, RemoveContainerOptions},
    errors::Error,
    image::CreateImageOptions,
    models::{DeviceMapping, HostConfig, Mount, MountPointTypeEnum, MountTypeEnum},
    Docker,
};
use futures::StreamExt;
use std::{collections::HashMap, os::unix::fs::MetadataExt, path::Path};
use tokio::sync::oneshot;

const OWNER: &str = "io.streamarr.lightrays.media-owner";

pub(super) struct DockerJobs {
    docker: Docker,
    roots: Vec<Mount>,
    owner: String,
    pulling: tokio::sync::Mutex<()>,
}

impl DockerJobs {
    pub async fn discover(docker: Docker) -> Result<(Self, String)> {
        let info = crate::runtime::docker::inspect_self(&docker).await?;
        let image = info.image.context("No runner image ID")?;
        let roots: Vec<_> = info
            .mounts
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
        let labels = info
            .config
            .and_then(|config| config.labels)
            .unwrap_or_default();
        let owner = format!(
            "{}:{}:{}",
            labels
                .get("com.docker.compose.project")
                .map(String::as_str)
                .unwrap_or("standalone"),
            labels
                .get("com.docker.compose.service")
                .map(String::as_str)
                .unwrap_or("lightrays"),
            std::env::var("LIGHTRAYS_INSTANCE")
                .ok()
                .filter(|s| !s.is_empty())
                .or(info.name)
                .or(info.id)
                .context("No runner identity")?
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
            jobs.remove(&id).await?;
        }
        Ok((jobs, image))
    }

    async fn ensure_image(&self, image: &str) -> Result<()> {
        if self.docker.inspect_image(image).await.is_ok() {
            return Ok(());
        }
        let _pull = self.pulling.lock().await;
        match self.docker.inspect_image(image).await {
            Ok(_) => return Ok(()),
            Err(Error::DockerResponseServerError {
                status_code: 404, ..
            }) if super::image_allowed(image) => (),
            Err(err) => return Err(err.into()),
        }
        let options = CreateImageOptions {
            from_image: image,
            ..Default::default()
        };
        let mut events = self.docker.create_image(Some(options), None, None);
        while let Some(event) = events.next().await {
            event?;
        }
        Ok(())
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
                    "NVIDIA_DRIVER_CAPABILITIES=compute,video,utility".into(),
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
}

#[async_trait]
impl Backend for DockerJobs {
    async fn run(&self, work: &Work, ready: Option<oneshot::Sender<()>>) -> Result<bool> {
        let config = self.config(work)?;
        self.ensure_image(&work.image).await?;
        let options = CreateContainerOptions {
            name: work.name(),
            platform: None,
        };
        let id = self
            .docker
            .create_container(Some(options), config)
            .await?
            .id;
        self.docker.start_container::<String>(&id, None).await?;
        if let Some(tx) = ready {
            let _ = tx.send(());
        }
        let mut wait = self.docker.wait_container::<String>(&id, None);
        match wait.next().await.context("Missing media exit status")? {
            Ok(code) => Ok(code.status_code == 0),
            Err(Error::DockerContainerWaitError { .. }) => Ok(false),
            Err(err) => Err(err.into()),
        }
    }

    async fn remove(&self, name: &str) -> Result<()> {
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
