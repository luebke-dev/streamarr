//! rqbit supports SOCKS5h for TCP, but always uses host sockets for native UDP
//! trackers and DHT. Feed it a private HTTP tracker for those two protocols.
//! Only the authenticated in-process SOCKS endpoint can reach this adapter.
mod dht;
mod udp;

use super::parser;
use crate::error::AppError;
use axum::{
    extract::{Path, RawQuery, State},
    http::StatusCode,
    routing::get,
    Router,
};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use librqbit_bencode::{bencode_serialize_to_writer, raw_value::RawValue, ByteBuf};
use serde::Serialize;
use std::{io, net::SocketAddr, sync::Arc, time::Duration};
use streamarr_downloader_common::vpn::{Proxy, ProxyStream, Tunnel};
use tokio::{sync::mpsc, time::timeout};
use tokio_util::task::AbortOnDropHandle;
use url::Url;

pub(super) struct Discovery {
    routes: Routes,
    _server: AbortOnDropHandle<()>,
}
struct Routes {
    host: String,
    dht: bool,
}

impl Discovery {
    pub fn start(proxy: &Proxy, dht: bool) -> io::Result<Self> {
        let (host, incoming) = proxy.local_service()?;
        let mut router = Router::new().route("/udp/{target}", get(udp_tracker));
        if dht {
            router = router.route("/dht", get(dht_lookup));
        }
        let app = router.with_state(proxy.tunnel());
        let task = tokio::spawn(async move {
            let _ = axum::serve(InProcess(incoming), app).await;
        });
        Ok(Self {
            routes: Routes { host, dht },
            _server: AbortOnDropHandle::new(task),
        })
    }

    pub fn magnet(&self, uri: &str) -> Result<String, AppError> {
        self.routes.magnet(uri)
    }

    pub fn torrent(&self, bytes: &[u8]) -> Result<Vec<u8>, AppError> {
        self.routes.torrent(bytes)
    }
}

struct InProcess(mpsc::Receiver<ProxyStream>);

impl axum::serve::Listener for InProcess {
    type Io = ProxyStream;
    type Addr = ();
    async fn accept(&mut self) -> (ProxyStream, ()) {
        match self.0.recv().await {
            Some(client) => (client, ()),
            None => std::future::pending().await,
        }
    }
    fn local_addr(&self) -> io::Result<()> {
        Ok(())
    }
}

impl Routes {
    fn trackers<'a>(
        &self,
        source: impl Iterator<Item = &'a str>,
        public: bool,
    ) -> Result<Vec<String>, AppError> {
        let mut trackers = Vec::new();
        for raw in source {
            let Ok(url) = Url::parse(raw) else { continue };
            if !url.has_host() {
                continue;
            }
            // Never hand the original URL back to rqbit on parse failure.
            match url.scheme() {
                "http" | "https" => trackers.push(url.into()),
                "udp" if url.port().is_some() => {
                    let target = URL_SAFE_NO_PAD.encode(url.as_str());
                    trackers.push(format!("http://{}/udp/{target}", self.host));
                }
                _ => continue,
            }
        }
        if public && self.dht {
            trackers.push(format!("http://{}/dht", self.host));
        }
        if trackers.is_empty() {
            return Err(AppError::InvalidTorrent(
                "No supported tracker or peer discovery method".into(),
            ));
        }
        Ok(trackers)
    }

    fn magnet(&self, uri: &str) -> Result<String, AppError> {
        let magnet = parser::magnet(uri)?;
        let hash = magnet
            .as_id20()
            .ok_or_else(|| AppError::InvalidTorrent("Missing v1 info hash".into()))?;
        // A magnet with trackers might be private until its metadata arrives.
        let trackers = self.trackers(
            magnet.trackers.iter().map(String::as_str),
            magnet.trackers.is_empty(),
        )?;
        let mut safe = Url::parse("magnet:").expect("constant URI");
        let mut pairs = safe.query_pairs_mut();
        pairs.append_pair("xt", &format!("urn:btih:{}", hash.as_string()));
        if let Some(name) = &magnet.name {
            pairs.append_pair("dn", name);
        }
        if let Some(files) = magnet.get_select_only() {
            pairs.append_pair(
                "so",
                &files
                    .iter()
                    .map(ToString::to_string)
                    .collect::<Vec<_>>()
                    .join(","),
            );
        }
        for tracker in trackers {
            pairs.append_pair("tr", &tracker);
        }
        drop(pairs);
        Ok(safe.into())
    }

    fn torrent(&self, bytes: &[u8]) -> Result<Vec<u8>, AppError> {
        #[derive(Serialize)]
        struct Descriptor<'a> {
            announce: &'a str,
            #[serde(rename = "announce-list")]
            trackers: &'a [&'a [String]],
            info: RawValue<&'a [u8]>,
        }
        let invalid = || AppError::InvalidTorrent("Invalid torrent file".into());
        let meta = librqbit::torrent_from_bytes(bytes).map_err(|_| invalid())?;
        let trackers = self.trackers(
            meta.iter_announce()
                .filter_map(|s| std::str::from_utf8(s.0).ok()),
            !meta.info.data.private,
        )?;
        let descriptor = Descriptor {
            announce: &trackers[0],
            trackers: &[&trackers],
            // Even non-canonical bencoding must keep its original info hash.
            info: RawValue(meta.info.raw_bytes.0),
        };
        let mut output = Vec::new();
        bencode_serialize_to_writer(&descriptor, &mut output).map_err(|_| invalid())?;
        Ok(output)
    }
}

type Reply = Result<Vec<u8>, StatusCode>;
const FAILED: StatusCode = StatusCode::BAD_GATEWAY;

async fn udp_tracker(
    State(tunnel): State<Arc<Tunnel>>,
    Path(target): Path<String>,
    RawQuery(query): RawQuery,
) -> Reply {
    let target = URL_SAFE_NO_PAD.decode(target).map_err(|_| FAILED)?;
    let url = Url::parse(std::str::from_utf8(&target).map_err(|_| FAILED)?).map_err(|_| FAILED)?;
    let query = query.ok_or(FAILED)?;
    timeout(Duration::from_secs(22), udp::announce(&tunnel, url, &query))
        .await
        .map_err(|_| FAILED)?
}

async fn dht_lookup(State(tunnel): State<Arc<Tunnel>>, RawQuery(query): RawQuery) -> Reply {
    let hash = binary(&query.ok_or(FAILED)?, "info_hash")?;
    let peers = timeout(Duration::from_secs(18), dht::lookup(&tunnel, hash))
        .await
        .map_err(|_| FAILED)?
        .map_err(|_| FAILED)?;
    reply(90, peers)
}

fn binary(query: &str, key: &str) -> Result<[u8; 20], StatusCode> {
    // The info hash and peer ID are arbitrary bytes. A UTF-8 form decoder
    // would silently replace invalid sequences before the tracker sees them.
    let (_, value) = query
        .split('&')
        .filter_map(|pair| pair.split_once('='))
        .find(|(k, _)| *k == key)
        .ok_or(FAILED)?;
    percent_encoding::percent_decode_str(value)
        .collect::<Vec<_>>()
        .try_into()
        .map_err(|_| FAILED)
}

fn reply(interval: i32, peers: impl IntoIterator<Item = SocketAddr>) -> Reply {
    #[derive(Serialize)]
    struct Response<'a> {
        interval: i32,
        peers: ByteBuf<'a>,
        peers6: ByteBuf<'a>,
    }
    let (mut v4, mut v6) = (Vec::new(), Vec::new());
    for peer in peers.into_iter().take(512) {
        if peer.port() == 0 {
            continue;
        }
        match peer {
            SocketAddr::V4(a) => {
                v4.extend(a.ip().octets());
                v4.extend(a.port().to_be_bytes());
            }
            SocketAddr::V6(a) => {
                v6.extend(a.ip().octets());
                v6.extend(a.port().to_be_bytes());
            }
        }
    }
    let mut output = Vec::new();
    bencode_serialize_to_writer(
        &Response {
            interval: interval.max(30),
            peers: ByteBuf(&v4),
            peers6: ByteBuf(&v6),
        },
        &mut output,
    )
    .map_err(|_| FAILED)?;
    Ok(output)
}
#[cfg(test)]
mod tests;
