//! Docker's socket belongs to the networkless runtime container. The API
//! speaks a bounded, one-operation protocol over a private Unix socket.
//! No Docker endpoint, host config, shell or arbitrary command is exposed.
mod client;
pub(super) mod game;
mod saves;
mod service;

pub(crate) use client::Client;
pub(crate) use service::serve;

use super::workload::ContainerStats;
use crate::media::executor::JobRequest;
use anyhow::{ensure, Result};
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use std::collections::HashSet;
use std::net::Ipv4Addr;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;

const SOCKET: &str = "/run/streamarr-runtime/control.sock";
const MAX_FRAME: usize = 256 * 1024;
const HANDSHAKE: Duration = Duration::from_secs(8);

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
enum Request {
    Ping,
    Start(Box<game::GameLaunch>),
    MountedBuilds,
    CheckGone {
        id: String,
    },
    CheckHome {
        owner: uuid::Uuid,
        app: String,
    },
    Game {
        name: String,
        action: Action,
    },
    Sweep {
        active: HashSet<String>,
        min_age_secs: i64,
    },
    Media(Box<JobRequest>),
    RemoveMedia {
        name: String,
    },
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
enum Action {
    Address,
    TestReady,
    Stats,
    Wait,
    Stop,
    Logs { lines: usize },
    Resize { width: u32, height: u32 },
}

#[derive(Serialize, Deserialize)]
enum Reply {
    Ready { valve_apparmor: bool },
    Ok,
    GameStarted(super::Started),
    HostManaged,
    Builds(Vec<super::installation::MountedBuild>),
    Exit(i64),
    Address(Ipv4Addr),
    Usage(ContainerStats),
    Removed(usize),
    MediaStarted,
    MediaFinished(bool),
    Busy,
    IncompatibleRunner,
    TestReady(bool),
    Rejected,
}

pub(crate) fn assigned_gpu(id: Option<&str>) -> Result<Option<crate::media::gpu::Gpu>> {
    let Some(id) = id else { return Ok(None) };
    let devices = crate::media::gpu::discover(std::path::Path::new("/"));
    devices
        .into_iter()
        .find(|card| card.id == id)
        .map(Some)
        .ok_or_else(|| anyhow::anyhow!("Unknown or inaccessible GPU"))
}

async fn send(
    stream: &mut (impl tokio::io::AsyncWrite + Unpin),
    value: &impl Serialize,
) -> Result<()> {
    let encoded = serde_json::to_vec(value)?;
    ensure!(encoded.len() <= MAX_FRAME, "Runtime message too large");
    stream.write_u32(encoded.len() as u32).await?;
    stream.write_all(&encoded).await?;
    Ok(())
}

async fn receive<T: DeserializeOwned>(stream: &mut UnixStream) -> Result<T> {
    let size = stream.read_u32().await? as usize;
    ensure!(
        (1..=MAX_FRAME).contains(&size),
        "Rejected runtime frame size"
    );
    let mut buffer = vec![0u8; size];
    stream.read_exact(&mut buffer).await?;
    serde_json::from_slice(&buffer).map_err(|_| anyhow::anyhow!("Invalid runtime request"))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn bounded_typed_messages() {
        let (mut client, mut worker) = UnixStream::pair().unwrap();
        send(&mut client, &Request::Ping).await.unwrap();
        assert!(matches!(
            receive::<Request>(&mut worker).await.unwrap(),
            Request::Ping
        ));
        client.write_u32(u32::MAX).await.unwrap();
        assert!(receive::<Request>(&mut worker).await.is_err());
        assert!(serde_json::from_str::<Request>(
            r#"{"Game":{"name":"x","action":{"Exec":{"cmd":[]}}}}"#
        )
        .is_err());
        assert!(serde_json::from_str::<Action>(
            r#"{"Resize":{"width":1280,"height":720,"cmd":[]}}"#
        )
        .is_err());
    }
}
