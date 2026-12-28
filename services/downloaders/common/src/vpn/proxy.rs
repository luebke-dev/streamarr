//! Adapt clients that expect OS TCP streams (reqwest, NNTP, rqbit) to
//! smoltcp. The listener is loopback-only, authenticated, and cannot dial
//! anything through the host. SOCKS5h passes names to the tunnel for DNS.
use super::tunnel::{offline, Tunnel};
use fast_socks5::{
    server::Socks5ServerProtocol, util::target_addr::TargetAddr, ReplyError, Socks5Command,
};
use std::io;
use std::net::SocketAddr;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::{
    net::{TcpListener, TcpStream},
    sync::mpsc,
    task::JoinSet,
    time::timeout,
};
use tokio_util::task::AbortOnDropHandle;
use uuid::Uuid;

const USER: &str = "streamarr";
const WEB: &str = "descriptor";
pub(super) const MAX_CONNECTIONS: usize = 512;
const HANDSHAKE: Duration = Duration::from_secs(8);

// A torrent session can provide an in-process HTTP adapter for protocols
// like BEP 15. Such requests never go to DNS or bind another listening port.
pub type ProxyStream = TcpStream;
type LocalService = Arc<Mutex<Option<(String, mpsc::Sender<ProxyStream>)>>>;
pub struct Proxy {
    tunnel: Arc<Tunnel>,
    address: SocketAddr,
    password: String,
    service: LocalService,
    server: AbortOnDropHandle<()>,
}

impl Proxy {
    pub(super) async fn start(tunnel: Arc<Tunnel>) -> io::Result<Self> {
        let listener = TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0)).await?;
        let address = listener.local_addr()?;
        let password = Uuid::new_v4().simple().to_string();
        let service: LocalService = Arc::default();
        let task = tokio::spawn(serve(
            listener,
            password.clone(),
            tunnel.clone(),
            service.clone(),
        ));
        Ok(Self {
            tunnel,
            address,
            password,
            service,
            server: AbortOnDropHandle::new(task),
        })
    }

    pub fn connected(&self) -> bool {
        !self.server.is_finished() && self.tunnel.connected()
    }

    pub fn url(&self) -> String {
        format!("socks5h://{USER}:{}@{}", self.password, self.address)
    }
    pub(super) fn web_url(&self) -> String {
        format!("socks5h://{WEB}:{}@{}", self.password, self.address)
    }
    pub fn tunnel(&self) -> Arc<Tunnel> {
        self.tunnel.clone()
    }

    pub fn local_service(&self) -> io::Result<(String, mpsc::Receiver<ProxyStream>)> {
        let (tx, rx) = mpsc::channel(64);
        let host = format!("{}.invalid", Uuid::new_v4().simple());
        self.service
            .lock()
            .map_err(|_| offline())?
            .replace((host.clone(), tx));
        Ok((host, rx))
    }

    pub(super) async fn connect(&self, host: &str, port: u16) -> io::Result<TcpStream> {
        if !self.connected() {
            return Err(offline());
        }
        tokio_socks::tcp::Socks5Stream::connect_with_password(
            self.address,
            (host, port),
            USER,
            &self.password,
        )
        .await
        .map(|s| s.into_inner())
        .map_err(|_| offline())
    }
}

async fn serve(
    listener: TcpListener,
    password: String,
    tunnel: Arc<Tunnel>,
    service: LocalService,
) {
    let mut connections = JoinSet::new();
    let password = Arc::new(password);
    loop {
        let socket = tokio::select! {
            Some(_) = connections.join_next(), if !connections.is_empty() => continue,
            incoming = listener.accept(), if connections.len() < MAX_CONNECTIONS => {
                let Ok((socket, _)) = incoming else {
                    // Local resource pressure and aborted handshakes are recoverable.
                    tokio::time::sleep(Duration::from_millis(250)).await;
                    continue
                };
                socket
            }
        };
        let auth = password.clone();
        let tunnel = tunnel.clone();
        let service = service.clone();
        connections.spawn(async move {
            let Ok(Ok(Some((mut client, mut destination)))) =
                timeout(Duration::from_secs(30), open(socket, auth, tunnel, service)).await
            else {
                return;
            };
            let _ = super::relay::forward(&mut client, &mut destination).await;
        });
    }
}

async fn open(
    socket: ProxyStream,
    secret: Arc<String>,
    tunnel: Arc<Tunnel>,
    service: LocalService,
) -> io::Result<Option<(ProxyStream, tokio_smoltcp::TcpStream)>> {
    let (proto, public_only, target) = timeout(HANDSHAKE, async {
        let (proto, mode) = Socks5ServerProtocol::accept_password_auth(socket, |u, p| {
            (p == *secret && (u == USER || u == WEB)).then_some(u == WEB)
        })
        .await?;
        let (proto, command, target) = proto.read_command().await?;
        if !matches!(command, Socks5Command::TCPConnect) {
            proto.reply_error(&ReplyError::CommandNotSupported).await?;
            return Err(fast_socks5::server::SocksServerError::AuthenticationRejected);
        }
        Ok((proto, mode == Some(true), target))
    })
    .await?
    .map_err(|_| offline())?;

    let (host, port) = match target {
        TargetAddr::Ip(a) => (a.ip().to_string(), a.port()),
        TargetAddr::Domain(h, p) => (h, p),
    };
    if !public_only && host.ends_with(".invalid") && port == 80 {
        let tx = service
            .lock()
            .map_err(|_| offline())?
            .as_ref()
            .filter(|(registered, _)| *registered == host)
            .map(|(_, tx)| tx.clone())
            .ok_or_else(offline)?;
        let client = proto
            .reply_success(SocketAddr::from(([127, 0, 0, 1], 0)))
            .await
            .map_err(|_| offline())?;
        tx.send(client).await.map_err(|_| offline())?;
        return Ok(None);
    }

    let peers = tunnel.resolve(&host, port).await?;
    if public_only && super::web::check_peers(&peers).is_err() {
        let _ = proto.reply_error(&ReplyError::ConnectionNotAllowed).await;
        return Err(offline());
    }
    // One unresponsive provider address must not consume the whole budget.
    let deadline = tokio::time::Instant::now() + Duration::from_secs(18);
    for (index, &addr) in peers.iter().enumerate() {
        let left = deadline.saturating_duration_since(tokio::time::Instant::now());
        let budget = left / (peers.len() - index) as u32;
        if let Ok(Ok(out)) = timeout(budget, tunnel.net(addr.ip())?.tcp_connect(addr)).await {
            let client = proto
                .reply_success(out.local_addr()?)
                .await
                .map_err(|_| offline())?;
            return Ok(Some((client, out)));
        }
    }
    let _ = proto.reply_error(&ReplyError::HostUnreachable).await;
    Err(offline())
}
