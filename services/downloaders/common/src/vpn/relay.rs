//! A TCP half-close must not pin a proxy slot forever. smoltcp can wait
//! for the final peer FIN even after the local client has gone away.
use std::{
    io,
    sync::atomic::{AtomicBool, Ordering::Relaxed},
    time::Duration,
};
use tokio::{
    io::{copy_bidirectional, AsyncRead, AsyncWrite},
    time::{timeout, Instant},
};
use tokio_util::io::InspectReader;

const CHECK: Duration = Duration::from_secs(10);
const DRAIN_IDLE: Duration = Duration::from_secs(30);
const OPEN_IDLE: Duration = Duration::from_secs(180);

pub(super) async fn forward(
    client: &mut (impl AsyncRead + AsyncWrite + Unpin),
    peer: &mut (impl AsyncRead + AsyncWrite + Unpin),
) -> io::Result<(u64, u64)> {
    let traffic = AtomicBool::new(false);
    let draining = AtomicBool::new(false);
    let inspect = |data: &[u8]| {
        if data.is_empty() {
            draining.store(true, Relaxed);
        }
        traffic.store(true, Relaxed);
    };
    let mut client = InspectReader::new(client, inspect);
    let mut peer = InspectReader::new(peer, inspect);
    let transfer = copy_bidirectional(&mut client, &mut peer);
    tokio::pin!(transfer);

    // Poll the same transfer on each tick to preserve buffers, backpressure
    // and TCP half-close semantics. The reverse side may still have a long
    // response to send after EOF. Traffic in either direction keeps it alive.
    let mut last_activity = Instant::now();
    loop {
        if let Ok(result) = timeout(CHECK, &mut transfer).await {
            return result;
        }
        if traffic.swap(false, Relaxed) {
            last_activity = Instant::now();
        }
        let limit = if draining.load(Relaxed) {
            DRAIN_IDLE
        } else {
            OPEN_IDLE
        };
        if last_activity.elapsed() >= limit {
            return Err(io::ErrorKind::TimedOut.into());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{duplex, AsyncReadExt, AsyncWriteExt};
    use tokio::time::sleep;

    #[tokio::test(start_paused = true)]
    async fn stalled_peer_releases_slot_after_client_fin() {
        let (mut client, mut local) = duplex(8);
        let (mut remote, mut peer) = duplex(8);
        client.shutdown().await.unwrap();
        let err = timeout(DRAIN_IDLE + 2 * CHECK, forward(&mut local, &mut remote))
            .await
            .unwrap()
            .unwrap_err();
        assert_eq!(err.kind(), io::ErrorKind::TimedOut);
        drop(remote);
        assert!(peer.write_all(b"stale").await.is_err());
    }

    #[tokio::test(start_paused = true)]
    async fn dead_open_peers_release_slots_without_a_fin() {
        let (_client, mut local) = duplex(8);
        let (mut remote, _peer) = duplex(8);
        let err = timeout(OPEN_IDLE + CHECK, forward(&mut local, &mut remote))
            .await
            .unwrap()
            .unwrap_err();
        assert_eq!(err.kind(), io::ErrorKind::TimedOut);
    }

    #[tokio::test(start_paused = true)]
    async fn a_full_wave_of_abandoned_connections_cannot_starve_the_next_one() {
        use super::super::proxy::MAX_CONNECTIONS;
        let mut tasks = tokio::task::JoinSet::new();
        let mut peers = Vec::with_capacity(MAX_CONNECTIONS);
        for _ in 0..MAX_CONNECTIONS {
            let (client, mut local) = duplex(16);
            let (mut remote, peer) = duplex(16);
            drop(client);
            peers.push(peer);
            tasks.spawn(async move { forward(&mut local, &mut remote).await });
        }
        let freed = timeout(DRAIN_IDLE + 2 * CHECK, async {
            let mut freed = 0;
            while let Some(join) = tasks.join_next().await {
                assert_eq!(join.unwrap().unwrap_err().kind(), io::ErrorKind::TimedOut);
                freed += 1;
            }
            freed
        })
        .await
        .unwrap();
        assert_eq!(freed, MAX_CONNECTIONS);
        for mut peer in peers {
            assert!(peer.write_all(b"stale").await.is_err());
        }
    }

    #[tokio::test(start_paused = true)]
    async fn an_open_upload_resets_the_inactivity_clock() {
        let (mut client, mut local) = duplex(8);
        let (mut remote, mut peer) = duplex(8);
        let transfer = tokio::spawn(async move { forward(&mut local, &mut remote).await });
        for i in 0..6 {
            sleep(6 * CHECK).await;
            client.write_u8(i).await.unwrap();
            assert_eq!(peer.read_u8().await.unwrap(), i);
        }
        client.shutdown().await.unwrap();
        peer.shutdown().await.unwrap();
        assert_eq!(transfer.await.unwrap().unwrap(), (6, 0));
    }

    #[tokio::test(start_paused = true)]
    async fn active_response_can_outlive_both_timeouts_after_half_close() {
        let (mut client, mut local) = duplex(8);
        let (mut remote, mut peer) = duplex(8);
        let transfer = tokio::spawn(async move { forward(&mut local, &mut remote).await });
        client.write_all(b"request").await.unwrap();
        client.shutdown().await.unwrap();
        let mut req = Vec::new();
        peer.read_to_end(&mut req).await.unwrap();
        assert_eq!(req, b"request");
        for i in 0..15 {
            sleep(2 * CHECK).await;
            peer.write_u8(i).await.unwrap();
            assert_eq!(client.read_u8().await.unwrap(), i);
        }
        peer.shutdown().await.unwrap();
        assert_eq!(transfer.await.unwrap().unwrap(), (7, 15));
    }
}
