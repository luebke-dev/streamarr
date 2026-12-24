//! BEP 15 via the same userspace UDP stack as DNS. No OS resolver or socket.
use super::{binary, reply, Reply, FAILED};
use aquatic_udp_protocol::{
    AnnounceEvent, AnnounceRequest, ConnectRequest, ConnectionId, InfoHash, Ipv4AddrBytes,
    NumberOfBytes, NumberOfPeers, PeerId, PeerKey, Port, Response, TransactionId,
};
use axum::http::StatusCode;
use std::{net::SocketAddr, time::Duration};
use streamarr_downloader_common::vpn::Tunnel;
use tokio::time::timeout;
use url::{Position, Url};
use uuid::Uuid;

fn transaction() -> TransactionId {
    TransactionId::new(Uuid::new_v4().as_u128() as i32)
}

fn request(query: &str, connection_id: ConnectionId) -> Result<AnnounceRequest, StatusCode> {
    let value = |key| {
        query
            .split('&')
            .filter_map(|s| s.split_once('='))
            .find(|(k, _)| *k == key)
            .map(|(_, v)| v)
    };
    let count = |key| value(key)?.parse().ok().map(NumberOfBytes::new);
    let event = match value("event") {
        Some("started") => AnnounceEvent::Started,
        Some("stopped") => AnnounceEvent::Stopped,
        Some("completed") => AnnounceEvent::Completed,
        _ => AnnounceEvent::None,
    };
    Ok(AnnounceRequest {
        connection_id,
        action_placeholder: Default::default(),
        transaction_id: transaction(),
        info_hash: InfoHash(binary(query, "info_hash")?),
        peer_id: PeerId(binary(query, "peer_id")?),
        bytes_downloaded: count("downloaded").ok_or(FAILED)?,
        bytes_left: count("left").ok_or(FAILED)?,
        bytes_uploaded: count("uploaded").ok_or(FAILED)?,
        event: event.into(),
        ip_address: Ipv4AddrBytes([0; 4]),
        key: PeerKey::new(
            value("key")
                .and_then(|n| n.parse::<u32>().ok())
                .ok_or(FAILED)? as i32,
        ),
        peers_wanted: NumberOfPeers::new(-1),
        port: Port::new(value("port").and_then(|n| n.parse().ok()).ok_or(FAILED)?),
    })
}

pub(super) async fn announce(tunnel: &Tunnel, url: Url, query: &str) -> Reply {
    if url.scheme() != "udp" {
        return Err(FAILED);
    }
    let host = url.host_str().ok_or(FAILED)?.trim_matches(['[', ']']);
    let targets = tunnel
        .resolve(host, url.port().ok_or(FAILED)?)
        .await
        .map_err(|_| FAILED)?;
    for peer in targets.into_iter().take(3) {
        if let Ok(Ok(response)) =
            timeout(Duration::from_secs(6), exchange(tunnel, peer, &url, query)).await
        {
            return Ok(response);
        }
    }
    Err(FAILED)
}

async fn exchange(tunnel: &Tunnel, peer: SocketAddr, url: &Url, query: &str) -> Reply {
    let socket = tunnel.udp(peer.is_ipv4()).await.map_err(|_| FAILED)?;
    let connect = ConnectRequest {
        transaction_id: transaction(),
    };
    let mut packet = Vec::new();
    connect.write_bytes(&mut packet).map_err(|_| FAILED)?;
    socket.send_to(&packet, peer).await.map_err(|_| FAILED)?;
    let mut buffer = [0; 16 * 1024];
    let (len, source) = socket.recv_from(&mut buffer).await.map_err(|_| FAILED)?;
    if peer != source {
        return Err(FAILED);
    }
    let Response::Connect(response) =
        Response::parse_bytes(&buffer[..len], peer.is_ipv4()).map_err(|_| FAILED)?
    else {
        return Err(FAILED);
    };
    if response.transaction_id != connect.transaction_id {
        return Err(FAILED);
    }
    let data = request(query, response.connection_id)?;
    packet.clear();
    data.write_bytes(&mut packet).map_err(|_| FAILED)?;
    // BEP 41 URLData preserves the tracker's path and passkey.
    for part in url[Position::BeforePath..Position::AfterQuery]
        .as_bytes()
        .chunks(255)
    {
        packet.extend([2, part.len() as u8]);
        packet.extend_from_slice(part);
    }
    socket.send_to(&packet, peer).await.map_err(|_| FAILED)?;
    let (len, source) = socket.recv_from(&mut buffer).await.map_err(|_| FAILED)?;
    if peer != source {
        return Err(FAILED);
    }
    match Response::parse_bytes(&buffer[..len], peer.is_ipv4()).map_err(|_| FAILED)? {
        Response::AnnounceIpv4(r) if r.fixed.transaction_id == data.transaction_id => reply(
            r.fixed.announce_interval.0.get(),
            r.peers
                .into_iter()
                .map(|p| SocketAddr::from((p.ip_address.0, p.port.0.get()))),
        ),
        Response::AnnounceIpv6(r) if r.fixed.transaction_id == data.transaction_id => reply(
            r.fixed.announce_interval.0.get(),
            r.peers
                .into_iter()
                .map(|p| SocketAddr::from((p.ip_address.0, p.port.0.get()))),
        ),
        _ => Err(FAILED),
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn query_preserves_binary_fields_and_rejects_malformed_requests() {
        let query="info_hash=%00%ff012345678901234567&peer_id=01234567890123456789&port=6881&event=started&key=4294967295&uploaded=1&downloaded=2&left=3";
        let data = request(query, ConnectionId::new(1)).unwrap();
        assert_eq!(data.info_hash.0, *b"\x00\xff012345678901234567");
        assert_eq!(data.key.0.get(), -1);
        assert_eq!(data.bytes_left.0.get(), 3);
        assert_eq!(AnnounceEvent::from(data.event), AnnounceEvent::Started);
        assert!(request(&query.replace("port=6881", "port=0"), ConnectionId::new(1)).is_err());
        assert!(request(&query.replace("%ff", ""), ConnectionId::new(1)).is_err());
    }
}
