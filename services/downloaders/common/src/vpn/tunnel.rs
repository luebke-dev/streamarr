//! A single connected UDP socket is the only Internet socket of a tunnel.
//! Both IP stacks live in this process and have no path to a host interface.
use super::profile::Profile;
use boringtun::noise::{Tunn, TunnResult};
use futures_util::{Sink, Stream};
use std::io;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::pin::Pin;
use std::sync::Arc;
use std::task::{Context, Poll};
use std::time::{Duration, Instant};
use tokio::net::UdpSocket;
use tokio::sync::{mpsc, watch};
use tokio_smoltcp::{
    device::{AsyncDevice, DeviceCapabilities},
    smoltcp::{
        iface,
        phy::Medium,
        wire::{HardwareAddress, IpCidr},
    },
    Net, NetConfig,
};
use tokio_util::{sync::PollSender, task::AbortOnDropHandle};

const RECHECK: Duration = Duration::from_secs(45);
pub(super) const STALE: Duration = Duration::from_secs(75);
const QUEUE: usize = 512;

#[derive(Default, Debug, Copy, Clone)]
pub(super) struct Stats {
    pub handshake: Option<i64>,
    pub sent: u64,
    pub received: u64,
    verified: Option<Instant>,
}

impl Stats {
    fn fresh(&self) -> bool {
        self.verified.is_some_and(|t| t.elapsed() < STALE)
    }
}

pub struct Tunnel {
    stacks: Vec<(IpAddr, Net)>,
    pub(super) dns: Vec<IpAddr>,
    state: watch::Receiver<Stats>,
    driver: AbortOnDropHandle<()>,
}

// Transmit queues are bounded even if the gateway goes away. On ingress,
// drop a full queue instead of stalling WireGuard timers and handshakes.
struct Device {
    rx: mpsc::Receiver<Vec<u8>>,
    tx: PollSender<Vec<u8>>,
    caps: DeviceCapabilities,
}

impl AsyncDevice for Device {
    fn capabilities(&self) -> &DeviceCapabilities {
        &self.caps
    }
}
impl Stream for Device {
    type Item = io::Result<Vec<u8>>;
    fn poll_next(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Self::Item>> {
        self.rx.poll_recv(cx).map(|p| p.map(Ok))
    }
}
impl Sink<Vec<u8>> for Device {
    type Error = io::Error;
    fn poll_ready(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        self.tx.poll_reserve(cx).map_err(|_| offline())
    }
    fn start_send(mut self: Pin<&mut Self>, packet: Vec<u8>) -> io::Result<()> {
        self.tx.send_item(packet).map_err(|_| offline())
    }
    fn poll_flush(self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<io::Result<()>> {
        Poll::Ready(Ok(()))
    }
    fn poll_close(mut self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<io::Result<()>> {
        self.tx.close();
        Poll::Ready(Ok(()))
    }
}

pub(super) fn offline() -> io::Error {
    io::Error::new(io::ErrorKind::NotConnected, "WireGuard unavailable")
}

pub(super) fn unspecified(v4: bool) -> IpAddr {
    if v4 {
        Ipv4Addr::UNSPECIFIED.into()
    } else {
        Ipv6Addr::UNSPECIFIED.into()
    }
}

// A single UDP socket carries every NNTP connection. Allow bursts to queue
// while the runtime is processing earlier packets. This is only a request:
// keep the host's limits and continue on the protected route if it fails.
#[cfg(feature = "large-udp-buffer")]
fn tune_receive_buffer(socket: &UdpSocket, requested: usize) -> io::Result<usize> {
    let socket = socket2::SockRef::from(socket);
    let current = socket.recv_buffer_size()?;
    if current >= requested {
        return Ok(current);
    }
    socket.set_recv_buffer_size(requested)?;
    // The kernel can clamp the request or include accounting overhead.
    socket.recv_buffer_size()
}

impl Tunnel {
    pub(super) async fn start(profile: Profile) -> io::Result<Arc<Self>> {
        let local = SocketAddr::new(unspecified(profile.endpoint.is_ipv4()), profile.listen_port);
        let socket = UdpSocket::bind(local).await?;
        #[cfg(feature = "large-udp-buffer")]
        match tune_receive_buffer(&socket, 4 * 1024 * 1024) {
            Ok(bytes) => tracing::debug!(bytes, "WireGuard receive buffer"),
            Err(error) => tracing::warn!(%error, "Could not enlarge WireGuard receive buffer"),
        }
        socket.connect(profile.endpoint).await?;
        let (output, outbound) = mpsc::channel(QUEUE);
        let mut stacks = Vec::new();
        let mut inputs = Inputs::default();
        for address in profile.addresses {
            let (input, rx) = mpsc::channel(QUEUE);
            let mut caps = DeviceCapabilities::default();
            caps.medium = Medium::Ip;
            caps.max_transmission_unit = profile.mtu;
            caps.max_burst_size = Some(32);
            let device = Device {
                rx,
                tx: PollSender::new(output.clone()),
                caps,
            };
            let mut iface = iface::Config::new(HardwareAddress::Ip);
            iface.random_seed = uuid::Uuid::new_v4().as_u128() as u64;
            let mut cfg = NetConfig::new(
                iface,
                IpCidr::new(address.into(), if address.is_ipv4() { 32 } else { 128 }),
                vec![address.into()],
            );
            cfg.buffer_size.tcp_rx_size = 512 * 1024;
            cfg.buffer_size.tcp_tx_size = 128 * 1024;
            cfg.buffer_size.udp_rx_size = 64 * 1024;
            cfg.buffer_size.udp_tx_size = 64 * 1024;
            if address.is_ipv4() {
                inputs.v4 = Some(input);
            } else {
                inputs.v6 = Some(input);
            }
            stacks.push((address, Net::new(device, cfg)));
        }

        let wireguard = Tunn::new(
            profile.private,
            profile.peer,
            profile.preshared.map(|k| *k),
            profile.keepalive,
            (uuid::Uuid::new_v4().as_u128() as u32) & 0x00ff_ffff,
            None,
        );
        let (status, state) = watch::channel(Stats::default());
        let driver = AbortOnDropHandle::new(tokio::spawn(drive(
            wireguard,
            socket,
            profile.endpoint.ip(),
            inputs,
            outbound,
            status,
        )));
        Ok(Arc::new(Self {
            stacks,
            dns: profile.dns,
            state,
            driver,
        }))
    }

    pub(super) fn stats(&self) -> Stats {
        *self.state.borrow()
    }
    pub fn connected(&self) -> bool {
        !self.driver.is_finished() && self.stats().fresh()
    }
    pub fn has_family(&self, v4: bool) -> bool {
        self.stacks.iter().any(|(ip, _)| ip.is_ipv4() == v4)
    }
    pub(super) fn net(&self, ip: IpAddr) -> io::Result<&Net> {
        if !self.connected() {
            return Err(offline());
        }
        self.stacks
            .iter()
            .find(|(addr, _)| addr.is_ipv4() == ip.is_ipv4())
            .map(|(_, net)| net)
            .ok_or_else(|| io::ErrorKind::AddrNotAvailable.into())
    }
    pub async fn udp(&self, v4: bool) -> io::Result<tokio_smoltcp::UdpSocket> {
        let ip = unspecified(v4);
        self.net(ip)?.udp_bind(SocketAddr::new(ip, 0)).await
    }
}

#[derive(Default)]
struct Inputs {
    v4: Option<mpsc::Sender<Vec<u8>>>,
    v6: Option<mpsc::Sender<Vec<u8>>>,
}

async fn drive(
    mut wireguard: Tunn,
    socket: UdpSocket,
    peer: IpAddr,
    inputs: Inputs,
    mut outgoing: mpsc::Receiver<Vec<u8>>,
    status: watch::Sender<Stats>,
) {
    let mut packet = vec![0u8; 65536];
    let mut output = vec![0u8; 65536];
    let mut tick = tokio::time::interval(Duration::from_millis(250));
    tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    let mut latest = Stats::default();
    let mut probe = None::<Instant>;
    let mut stats_tick = Instant::now();
    loop {
        tokio::select! {
            result=socket.recv(&mut packet)=>{
                let Ok(n)=result else {
                    // A connected UDP socket can report an ICMP error when
                    // the peer is restarting. Keep polling the same peer.
                    tokio::time::sleep(Duration::from_millis(100)).await;
                    continue
                };
                if n == 0 {continue;}
                let mut data=&packet[..n];
                loop {
                    match wireguard.decapsulate(Some(peer),data,&mut output){
                        TunnResult::WriteToNetwork(frame)=>{
                            let _=socket.send(frame).await;
                            data=&[];
                        }
                        TunnResult::WriteToTunnelV4(inner,_)=>{
                            if let Some(tx)=&inputs.v4 {let _=tx.try_send(inner.to_vec());}
                            latest.verified=Some(Instant::now());
                            break
                        }
                        TunnResult::WriteToTunnelV6(inner,_)=>{
                            if let Some(tx)=&inputs.v6 {let _=tx.try_send(inner.to_vec());}
                            latest.verified=Some(Instant::now());
                            break
                        }
                        _ => break,
                    }
                }
            }
            data=outgoing.recv()=>{
                let Some(data)=data else {break};
                if let TunnResult::WriteToNetwork(frame)=wireguard.encapsulate(&data,&mut output){
                    let _=socket.send(frame).await;
                }
            }
            _=tick.tick()=>{
                if let TunnResult::WriteToNetwork(frame)=wireguard.update_timers(&mut output){
                    let _=socket.send(frame).await;
                }
                // Reachability comes from authenticated tunnel traffic, never
                // merely from the host UDP socket having been opened.
                if latest.verified.is_none_or(|t|t.elapsed() >= RECHECK)
                    && probe.is_none_or(|t|t.elapsed() >= Duration::from_secs(5)) {
                    probe=Some(Instant::now());
                    if let TunnResult::WriteToNetwork(frame)=wireguard.format_handshake_initiation(&mut output,false){
                        let _=socket.send(frame).await;
                    }
                }
            }
        }
        if latest.handshake.is_none() || stats_tick.elapsed() >= Duration::from_millis(250) {
            stats_tick = Instant::now();
            let (handshake, sent, received, _, _) = wireguard.stats();
            if let Some(elapsed) = handshake {
                latest.handshake = Some(chrono::Utc::now().timestamp() - elapsed.as_secs() as i64);
                latest.verified = latest.verified.max(Instant::now().checked_sub(elapsed));
            }
            latest.sent = sent as u64;
            latest.received = received as u64;
            status.send_replace(latest);
        }
    }
}

#[cfg(all(test, feature = "large-udp-buffer"))]
mod tests {
    use super::*;
    use socket2::SockRef;

    #[tokio::test]
    async fn receive_buffer_obeys_the_host_limit_and_preserves_a_larger_buffer() {
        let socket = UdpSocket::bind("127.0.0.1:0").await.unwrap();
        let reference = UdpSocket::bind("127.0.0.1:0").await.unwrap();
        let expected = SockRef::from(&reference);
        let requested = 4 * 1024 * 1024;
        // Compare with the kernel's own result, including any clamping.
        expected.set_recv_buffer_size(requested).unwrap();
        let actual = SockRef::from(&socket);
        actual.set_recv_buffer_size(16 * 1024).unwrap();
        let size = tune_receive_buffer(&socket, requested).unwrap();
        assert_eq!(size, expected.recv_buffer_size().unwrap());
        assert_eq!(size, actual.recv_buffer_size().unwrap());
        assert_eq!(tune_receive_buffer(&socket, 1024).unwrap(), size);
        assert_eq!(size, actual.recv_buffer_size().unwrap());
    }
}
