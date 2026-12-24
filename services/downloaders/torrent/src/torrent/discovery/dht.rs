//! Use only the sans-IO DHT core. The system UDP driver is not compiled.
//! One bounded, read-only lookup per announce, no background peer advertising.
use frostwire_dht::{
    events::{Event, OpId},
    settings::DhtSettings,
    time::Time,
    tracker::Dht,
    Sha1Hash,
};
use std::{collections::HashSet, io, net::SocketAddr, time::Duration};
use streamarr_downloader_common::vpn::Tunnel;
use tokio::time::{timeout, Instant};

pub(super) async fn lookup(tunnel: &Tunnel, hash: [u8; 20]) -> io::Result<Vec<SocketAddr>> {
    let mut seeds = Vec::new();
    for router in librqbit::dht::DHT_BOOTSTRAP {
        let Some((host, port)) = router.rsplit_once(':') else {
            continue;
        };
        let Ok(port) = port.parse() else { continue };
        if let Ok(Ok(addrs)) = timeout(Duration::from_secs(4), tunnel.resolve(host, port)).await {
            seeds.extend(addrs);
        }
    }
    if seeds.is_empty() {
        return Err(io::ErrorKind::AddrNotAvailable.into());
    }
    let (peers4, peers6) = tokio::join!(
        family(tunnel, &seeds, hash, true),
        family(tunnel, &seeds, hash, false)
    );
    let mut peers = peers4?;
    peers.extend(peers6?);
    Ok(peers)
}

async fn family(
    tunnel: &Tunnel,
    seeds: &[SocketAddr],
    hash: [u8; 20],
    v4: bool,
) -> io::Result<Vec<SocketAddr>> {
    let seeds: Vec<_> = seeds
        .iter()
        .copied()
        .filter(|s| s.is_ipv4() == v4)
        .collect();
    if seeds.is_empty() {
        return Ok(Vec::new());
    }
    let socket = tunnel.udp(v4).await?;
    let mut dht = Dht::builder(DhtSettings {
        read_only: true,
        ..Default::default()
    })
    .build();
    let id = dht.add_socket(socket.local_addr()?, None, Time::ZERO);
    for seed in seeds {
        dht.add_router_node(seed);
    }
    let start = Instant::now();
    let now = || Time::from_duration(start.elapsed());
    dht.start(now());
    let target = Sha1Hash(hash);
    let mut pending = None;
    let mut buffer = [0; 4096];
    let mut peers = HashSet::new();
    while start.elapsed() < Duration::from_secs(8) && tunnel.connected() {
        dht.poll(now());
        while let Some(event) = dht.poll_event() {
            match event {
                Event::BootstrapDone if pending.is_none() => {
                    pending = Some(dht.get_peers(target, now()))
                }
                _ if pending.is_some() && event.ends_operation() && event.op() == pending => {
                    return Ok(peers.into_iter().collect())
                }
                _ => peers.extend(reply_peers(&event, pending, target)),
            }
        }
        if pending.is_none() && start.elapsed() > Duration::from_secs(2) {
            pending = Some(dht.get_peers(target, now()));
        }
        while let Some(packet) = dht.poll_transmit() {
            socket.send_to(&packet.payload, packet.to).await?;
        }
        if peers.len() >= 32 {
            break;
        }
        if let Ok(result) = timeout(Duration::from_millis(100), socket.recv_from(&mut buffer)).await
        {
            let (len, from) = result?;
            dht.incoming_packet(id, from, &buffer[..len], now());
        }
    }
    Ok(peers.into_iter().collect())
}

// The tracker wraps each traversal reply in its own operation. Bootstrap
// lookups also ask for peers, so match both the operation and the info hash.
fn reply_peers(event: &Event, pending: Option<OpId>, target: Sha1Hash) -> &[SocketAddr] {
    let Event::Operation { op, result } = event else {
        return &[];
    };
    match result.as_ref() {
        Event::GetPeersReply {
            target: found,
            peers,
        } if Some(*op) == pending && *found == target => peers,
        _ => &[],
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_peers_from_the_requested_lookup_are_returned() {
        let target = Sha1Hash([1; 20]);
        let peer = SocketAddr::from(([198, 51, 100, 5], 6881));
        let event = Event::Operation {
            op: OpId(3),
            result: Box::new(Event::GetPeersReply {
                target,
                peers: vec![peer],
            }),
        };
        assert_eq!(reply_peers(&event, Some(OpId(3)), target), &[peer]);
        assert!(reply_peers(&event, Some(OpId(4)), target).is_empty());
        assert!(reply_peers(&event, None, target).is_empty());
        assert!(reply_peers(&event, Some(OpId(3)), Sha1Hash([2; 20])).is_empty());
    }
}
