//! One runtime connection per host. Game sessions and media jobs share
//! the connection, but have separate lifecycle and permission requirements.

pub(crate) mod control;
pub(crate) mod docker;
pub(crate) mod installation;
mod inventory;
pub(crate) mod kubernetes;
pub(crate) mod launch;
pub(crate) mod local_apps;
pub(crate) mod packages;
pub(crate) mod sockets;
mod steam;
pub(crate) mod workload;

use anyhow::Result;
use async_trait::async_trait;
use workload::{ContainerConfig, ContainerSession, ContainerStats};

use crate::config::{RuntimeBackend, ServerConfig};
use std::sync::Arc;

mod game_network;

pub(crate) enum Connection {
    Docker(control::Client),
    Kubernetes(kube::Client),
}

impl Connection {
    pub async fn open(backend: RuntimeBackend) -> Result<Self> {
        match backend {
            RuntimeBackend::Docker => Ok(Self::Docker(control::Client::connect().await?)),
            RuntimeBackend::Kubernetes => Ok(Self::Kubernetes(kube::Client::try_default().await?)),
        }
    }

    pub fn games(&self, config: &ServerConfig) -> Arc<dyn Runtime> {
        match self {
            Self::Docker(client) => Arc::new(client.clone()),
            Self::Kubernetes(client) => {
                Arc::new(kubernetes::KubernetesRunner::new(client.clone(), config))
            }
        }
    }
}

/// The broker, rather than a caller or the container, identifies the runner it started.
#[derive(serde::Serialize, serde::Deserialize)]
pub struct Started {
    pub name: String,
    pub runner_pin: Option<String>,
}

#[async_trait]
pub trait Runtime: Send + Sync {
    /// Whether this host operator made the fixed Valve sandbox available.
    async fn valve_apparmor(&self) -> bool {
        false
    }

    /// Health check — returns `Ok(())` if the backend is reachable.
    async fn ping(&self) -> Result<()>;

    /// Spawn a workload with the given configuration. Returns a name
    /// that subsequent calls can use to refer to it.
    async fn start(
        &self,
        config: &ContainerConfig,
        session: &ContainerSession,
        request: &launch::LaunchRequest,
    ) -> Result<Started>;

    /// Block until the workload exits and return its exit code. Returns
    /// `137` (SIGKILL) when the runtime can't determine an exit code.
    async fn wait_for_exit(&self, name: &str) -> i64;

    /// Address assigned by the runtime to this session's RetroArch receiver.
    async fn gamepad_address(&self, name: &str) -> Result<std::net::Ipv4Addr>;

    /// Append the tail of the workload's logs to the coordinator log
    /// stream. No-op when the runtime exposes log dumps as opt-in only.
    async fn dump_logs(&self, name: &str, tail_lines: usize);

    /// Stop the workload gracefully and clean up.
    async fn stop(&self, name: &str) -> Result<()>;

    /// Confirm absence independently of the compositor's in-memory session map.
    async fn mounted_builds(&self) -> Result<Vec<installation::MountedBuild>> {
        anyhow::bail!("Cannot verify build mounts")
    }

    async fn test_ready(&self, _name: &str) -> Result<bool> {
        Ok(false)
    }

    async fn check_gone(&self, _session_id: &str) -> Result<()> {
        anyhow::bail!("Cannot verify removal")
    }

    /// Only synchronous runtimes can snapshot a quiescent game directory.
    async fn stop_game(&self, name: &str, _owner: &str, _app: Option<&str>) -> Result<()> {
        self.stop(name).await
    }

    /// One-shot resource usage snapshot.
    async fn stats(&self, name: &str) -> Result<ContainerStats>;

    /// Only a fixed output resize is permitted across the runtime boundary.
    async fn resize(&self, _name: &str, _width: u32, _height: u32) -> Result<()> {
        anyhow::bail!("resize is not supported by this runtime backend")
    }

    /// Remove workloads that belong to the reserved Coordinator namespace but
    /// are not in `active` (orphans left behind by a crashed process, or a
    /// workload the in-memory session map has lost track of).
    ///
    /// `min_age_secs` guards against racing a concurrent launch: workloads
    /// younger than that are skipped. Returns the number removed. Defaults
    /// to a no-op for backends where the cluster/API already reclaims
    /// orphaned workloads (e.g. Kubernetes owner references / TTLs).
    async fn reconcile_orphans(
        &self,
        _active: &std::collections::HashSet<String>,
        _min_age_secs: i64,
    ) -> usize {
        0
    }
}
