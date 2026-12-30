//! Network policy shared by the bundled downloaders.
//!
//! Every job owns a read lease for its whole lifetime. A profile change
//! requires an exclusive lease, retires old clients and only then acknowledges
//! the change. A required tunnel that cannot start is a *blocked* route.
mod api;
mod dns;
mod exit;
pub(crate) use api::Status;
mod profile;
mod proxy;
mod relay;
mod store;
mod tunnel;
mod web;

use crate::auth::ServiceAuth;
pub use proxy::{Proxy, ProxyStream};
use rusqlite::Connection;
use std::{
    future::Future,
    io,
    sync::{Arc, Mutex},
    time::Duration,
};
use store::{Policy, Store};
use tokio::{
    net::TcpStream,
    sync::{OwnedRwLockReadGuard, RwLock},
    time::{timeout, Instant},
};
use tunnel::offline;
pub use tunnel::Tunnel;
use web::fetch;

#[derive(Debug, PartialEq, Eq)]
pub enum DescriptorError {
    Invalid(&'static str),
    Unavailable,
}

impl From<io::Error> for DescriptorError {
    fn from(error: io::Error) -> Self {
        match error.kind() {
            io::ErrorKind::InvalidInput => Self::Invalid("Expected a public HTTPS download URL"),
            io::ErrorKind::InvalidData => Self::Invalid("Descriptor exceeds the size limit"),
            io::ErrorKind::NotFound => Self::Invalid("Descriptor no longer available"),
            _ => Self::Unavailable,
        }
    }
}

pub trait Resources: Default + Send + Sync + 'static {
    /// Opt in when idle connections can be discarded between transfers.
    const RECONNECT_STALE_TUNNEL: bool = false;

    /// Authenticated NNTP connections currently in use, or live peer links.
    /// This must only observe resources, never initialize them.
    fn connections(&self) -> usize {
        0
    }

    fn shutdown(&mut self) -> impl Future<Output = ()> + Send;
}
impl Resources for () {
    async fn shutdown(&mut self) {}
}

pub struct Network<R = ()>(Arc<Inner<R>>);
struct Inner<R> {
    store: Store,
    access: Arc<RwLock<Access<R>>>,
}
impl<R> Clone for Network<R> {
    fn clone(&self) -> Self {
        Self(self.0.clone())
    }
}

pub struct Access<R> {
    policy: Policy,
    route: Route,
    generation: u64,
    last_attempt: Instant,
    pub resources: R,
}

enum Route {
    Direct(reqwest::Client),
    Protected {
        proxy: Arc<Proxy>,
        http: reqwest::Client,
        exit: exit::ExitMonitor,
    },
    Blocked,
}

impl Route {
    async fn start(store: &Store, policy: &Policy) -> io::Result<Self> {
        let client = reqwest::Client::builder()
            .no_proxy()
            .https_only(true)
            .redirect(reqwest::redirect::Policy::none())
            .referer(false)
            .connect_timeout(Duration::from_secs(30))
            .timeout(Duration::from_secs(60));
        if !policy.enabled {
            let direct = client
                .dns_resolver(web::PublicResolver)
                .build()
                .map_err(|_| offline())?;
            return Ok(Self::Direct(direct));
        }
        let profile = store.unseal(policy).map_err(|_| offline())?;
        let proxy = Arc::new(Proxy::start(Tunnel::start(profile).await?).await?);
        let via = reqwest::Proxy::all(proxy.web_url()).map_err(|_| offline())?;
        let http = client.proxy(via).build().map_err(|_| offline())?;
        let exit = exit::ExitMonitor::start(&proxy, &http);
        Ok(Self::Protected { proxy, http, exit })
    }
}

// A cached NNTP pool must never keep a replaced tunnel alive or convert
// a missing proxy to a direct socket.
#[derive(Clone)]
pub enum Dialer {
    Direct,
    Protected(std::sync::Weak<Proxy>),
    Blocked,
}

impl Dialer {
    pub async fn connect(&self, host: &str, port: u16, budget: Duration) -> io::Result<TcpStream> {
        match self {
            Self::Blocked => Err(offline()),
            Self::Protected(proxy) => {
                proxy
                    .upgrade()
                    .ok_or_else(offline)?
                    .connect(host, port)
                    .await
            }
            Self::Direct => {
                let peers: Vec<_> = tokio::net::lookup_host((host, port)).await?.collect();
                let deadline = Instant::now() + budget;
                let mut last = io::ErrorKind::AddrNotAvailable.into();
                for (i, peer) in peers.iter().enumerate() {
                    let left = deadline.saturating_duration_since(Instant::now());
                    match timeout(left / (peers.len() - i) as u32, TcpStream::connect(peer)).await {
                        Ok(Ok(stream)) => return Ok(stream),
                        Ok(Err(err)) => last = err,
                        Err(_) => last = io::ErrorKind::TimedOut.into(),
                    }
                }
                Err(last)
            }
        }
    }
}

impl<R> Access<R> {
    pub fn generation(&self) -> u64 {
        self.generation
    }

    pub fn ready(&self) -> bool {
        self.proxy().is_ok()
    }

    // Only an explicitly direct route produces Ok(None).
    pub fn proxy(&self) -> io::Result<Option<&Arc<Proxy>>> {
        match &self.route {
            Route::Direct(_) => Ok(None),
            Route::Protected { proxy, .. } if proxy.connected() => Ok(Some(proxy)),
            _ => Err(offline()),
        }
    }
    pub fn dialer(&self) -> Dialer {
        match &self.route {
            Route::Direct(_) => Dialer::Direct,
            Route::Protected { proxy, .. } => Dialer::Protected(Arc::downgrade(proxy)),
            Route::Blocked => Dialer::Blocked,
        }
    }
    /// Keep a lease while streaming. The caller must validate provider paths
    /// and recheck each redirect. The shared client never follows them.
    pub fn public_request(
        &self,
        method: reqwest::Method,
        url: reqwest::Url,
    ) -> io::Result<reqwest::RequestBuilder> {
        Ok(self.http()?.request(method, web::destination(url)?))
    }

    fn http(&self) -> io::Result<&reqwest::Client> {
        match &self.route {
            Route::Direct(client) => Ok(client),
            Route::Protected { proxy, http, .. } if proxy.connected() => Ok(http),
            _ => Err(offline()),
        }
    }
}

/// A policy may only change when all descriptors, jobs and connection
/// attempts have released their read leases.
pub type Lease<R> = OwnedRwLockReadGuard<Access<R>>;

impl<R: Resources> Access<R> {
    fn should_reconnect(&self) -> bool {
        if self.policy.sealed.is_none() {
            return false;
        }
        match &self.route {
            Route::Direct(_) => false,
            Route::Blocked => self.last_attempt.elapsed() >= Duration::from_secs(5),
            // The tunnel already retries handshakes on the same socket.
            // A stale UDP mapping may require a new socket and handshake.
            Route::Protected { proxy, .. } => {
                R::RECONNECT_STALE_TUNNEL
                    && self.last_attempt.elapsed() >= tunnel::STALE
                    && !proxy.connected()
            }
        }
    }

    async fn retire_resources(&mut self) {
        self.resources.shutdown().await;
        self.resources = R::default();
    }

    async fn activate(&mut self, store: &Store, policy: Policy) {
        self.route = Route::Blocked;
        self.generation += 1;
        self.policy = policy;
        self.last_attempt = Instant::now();
        self.route = Route::start(store, &self.policy)
            .await
            .unwrap_or(Route::Blocked);
    }
}

impl<R: Resources> Network<R> {
    pub async fn open(conn: Arc<Mutex<Connection>>, auth: &ServiceAuth) -> io::Result<Self> {
        let store = Store::open(conn, auth)?;
        let policy = store.read().unwrap_or(Policy::BLOCKED);
        let route = Route::start(&store, &policy)
            .await
            .unwrap_or(Route::Blocked);
        Ok(Self(Arc::new(Inner {
            store,
            access: Arc::new(RwLock::new(Access {
                policy,
                route,
                generation: 1,
                last_attempt: Instant::now(),
                resources: R::default(),
            })),
        })))
    }

    pub async fn acquire(&self) -> Lease<R> {
        let mut access = self.0.access.clone().read_owned().await;
        // Only rotate a route once every transfer has released its lease.
        // Recheck under the exclusive lock in case another caller recovered it.
        if access.should_reconnect() {
            drop(access);
            if let Ok(mut active) = self.0.access.try_write() {
                if active.should_reconnect() {
                    let policy = active.policy.clone();
                    if matches!(active.route, Route::Protected { .. }) {
                        tracing::warn!("Reopening unresponsive WireGuard tunnel");
                        active.retire_resources().await;
                    }
                    active.activate(&self.0.store, policy).await;
                }
            }
            access = self.0.access.clone().read_owned().await;
        }
        access
    }

    /// Fetch NZB and torrent descriptors under the very same policy as the payload.
    pub async fn fetch(&self, url: &str) -> Result<Vec<u8>, DescriptorError> {
        let access = self.acquire().await;
        fetch(access.http()?, url, 16 * 1024 * 1024)
            .await
            .map_err(Into::into)
    }
}

#[cfg(test)]
mod tests;
