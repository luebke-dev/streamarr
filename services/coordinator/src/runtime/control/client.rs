//! The only Docker-mode connection available to the streaming process.
use super::{game::GameLaunch, receive, saves, send, Action, Reply, Request, HANDSHAKE, SOCKET};
use crate::media::executor::JobRequest;
use crate::runtime::{
    launch::LaunchRequest,
    local_apps::ProfileBusy,
    workload::{ContainerConfig, ContainerSession, ContainerStats},
    Runtime,
};
use anyhow::{bail, Context, Result};
use async_trait::async_trait;
use std::{collections::HashSet, net::Ipv4Addr, time::Duration};
use tokio::{net::UnixStream, sync::oneshot, time::timeout};

#[derive(Clone)]
pub(crate) struct Client;

impl Client {
    pub async fn connect() -> Result<Self> {
        let client = Self;
        timeout(HANDSHAKE, client.ping())
            .await
            .context("No runtime broker")??;
        Ok(client)
    }

    async fn open(request: Request) -> Result<UnixStream> {
        timeout(HANDSHAKE, async {
            let mut socket = UnixStream::connect(SOCKET)
                .await
                .context("Cannot connect to the local runtime broker")?;
            send(&mut socket, &request).await?;
            Ok(socket)
        })
        .await?
    }

    async fn next(stream: &mut UnixStream) -> Result<Reply> {
        match receive(stream).await? {
            Reply::Busy => Err(ProfileBusy.into()),
            Reply::IncompatibleRunner => {
                Err(crate::runtime::installation::IncompatibleRunner.into())
            }
            Reply::Rejected => {
                bail!("Runtime refused the operation. Check the coordinator-runtime log.")
            }
            reply => Ok(reply),
        }
    }

    async fn call(request: Request) -> Result<Reply> {
        let mut sock = Self::open(request).await?;
        timeout(Duration::from_secs(300), Self::next(&mut sock)).await?
    }

    /// Only a standard, unmounted home is safe for player file operations.
    pub(crate) async fn check_home(owner: uuid::Uuid, app: &str) -> Result<bool> {
        match Self::call(Request::CheckHome {
            owner,
            app: app.into(),
        })
        .await?
        {
            Reply::Ok => Ok(true),
            Reply::HostManaged => Ok(false),
            _ => bail!("Unexpected save profile check response"),
        }
    }

    async fn game(name: &str, action: Action) -> Result<Reply> {
        Self::call(Request::Game {
            name: name.to_owned(),
            action,
        })
        .await
    }

    pub(crate) async fn media(
        &self,
        job: JobRequest,
        ready: Option<oneshot::Sender<()>>,
    ) -> Result<bool> {
        let mut sock = Self::open(Request::Media(Box::new(job))).await?;
        match Self::next(&mut sock).await? {
            Reply::MediaStarted => {
                if let Some(tx) = ready {
                    let _ = tx.send(());
                }
            }
            _ => bail!("Media job did not start"),
        }
        match Self::next(&mut sock).await? {
            Reply::MediaFinished(ok) => Ok(ok),
            _ => bail!("Missing media job result"),
        }
    }

    pub(crate) async fn remove_media(&self, name: &str) -> Result<()> {
        match Self::call(Request::RemoveMedia { name: name.into() }).await? {
            Reply::Ok => Ok(()),
            _ => bail!("Unexpected media cleanup response"),
        }
    }
}

#[async_trait]
impl Runtime for Client {
    async fn valve_apparmor(&self) -> bool {
        matches!(
            timeout(HANDSHAKE, Self::call(Request::Ping)).await,
            Ok(Ok(Reply::Ready {
                valve_apparmor: true
            }))
        )
    }

    async fn ping(&self) -> Result<()> {
        match Self::call(Request::Ping).await? {
            Reply::Ready { .. } => Ok(()),
            _ => bail!("Invalid runtime reply"),
        }
    }
    async fn start(
        &self,
        config: &ContainerConfig,
        session: &ContainerSession,
        request: &LaunchRequest,
    ) -> Result<crate::runtime::Started> {
        let launch = GameLaunch::new(config, session, request);
        match Self::call(Request::Start(Box::new(launch))).await? {
            Reply::GameStarted(started) => Ok(started),
            _ => bail!("Missing workload name"),
        }
    }
    async fn gamepad_address(&self, name: &str) -> Result<Ipv4Addr> {
        match Self::game(name, Action::Address).await? {
            Reply::Address(ip) => Ok(ip),
            _ => bail!("Missing gamepad address"),
        }
    }
    async fn wait_for_exit(&self, name: &str) -> i64 {
        // A game may run for days. A broker restart is not a game exit.
        for retry in 0..=10 {
            if retry > 0 {
                tokio::time::sleep(Duration::from_secs(1)).await;
            }
            if let Ok(mut sock) = Self::open(Request::Game {
                name: name.to_owned(),
                action: Action::Wait,
            })
            .await
            {
                if let Ok(Reply::Exit(code)) = Self::next(&mut sock).await {
                    return code;
                }
            }
        }
        log::warn!("Lost track of game {name} after runtime reconnect attempts");
        137
    }
    async fn dump_logs(&self, name: &str, lines: usize) {
        if let Err(e) = Self::game(name, Action::Logs { lines }).await {
            log::warn!("Game log request failed: {e}")
        }
    }
    async fn mounted_builds(&self) -> Result<Vec<crate::runtime::installation::MountedBuild>> {
        match Self::call(Request::MountedBuilds).await? {
            Reply::Builds(rows) => Ok(rows),
            _ => bail!("Missing build inventory"),
        }
    }

    async fn test_ready(&self, name: &str) -> Result<bool> {
        match Self::game(name, Action::TestReady).await? {
            Reply::TestReady(ready) => Ok(ready),
            _ => bail!("Cannot verify startup"),
        }
    }

    async fn check_gone(&self, session_id: &str) -> Result<()> {
        match Self::call(Request::CheckGone {
            id: session_id.to_owned(),
        })
        .await?
        {
            Reply::Ok => Ok(()),
            _ => bail!("Missing confirmation of workload removal"),
        }
    }

    async fn stop(&self, name: &str) -> Result<()> {
        match Self::game(name, Action::Stop).await? {
            Reply::Ok => Ok(()),
            _ => bail!("Invalid game stop acknowledgement"),
        }
    }
    async fn stop_game(&self, name: &str, owner: &str, app: Option<&str>) -> Result<()> {
        self.stop(name).await?;
        saves::after_stop(name, owner, app).await
    }
    async fn stats(&self, name: &str) -> Result<ContainerStats> {
        match Self::game(name, Action::Stats).await? {
            Reply::Usage(usage) => Ok(usage),
            _ => bail!("Missing game resource usage"),
        }
    }
    async fn resize(&self, name: &str, width: u32, height: u32) -> Result<()> {
        match Self::game(name, Action::Resize { width, height }).await? {
            Reply::Ok => Ok(()),
            _ => bail!("Invalid resize response"),
        }
    }
    async fn reconcile_orphans(&self, active: &HashSet<String>, min_age_secs: i64) -> usize {
        match Self::call(Request::Sweep {
            active: active.clone(),
            min_age_secs,
        })
        .await
        {
            Ok(Reply::Removed(n)) => n,
            _ => {
                log::warn!("Game cleanup failed");
                0
            }
        }
    }
}
