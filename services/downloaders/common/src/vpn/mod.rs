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
mod store;
mod tunnel;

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

pub trait Resources: Default + Send + Sync + 'static {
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
            .connect_timeout(Duration::from_secs(30))
            .timeout(Duration::from_secs(60));
        if !policy.enabled {
            return Ok(Self::Direct(client.build().map_err(|_| offline())?));
        }
        let profile = store.unseal(policy).map_err(|_| offline())?;
        let proxy = Arc::new(Proxy::start(Tunnel::start(profile).await?).await?);
        let via = reqwest::Proxy::all(proxy.url()).map_err(|_| offline())?;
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
        // A temporarily unavailable local bind is retryable. There is no
        // alternative route when the policy requires a VPN.
        if matches!(access.route, Route::Blocked)
            && access.policy.sealed.is_some()
            && access.last_attempt.elapsed() >= Duration::from_secs(5)
        {
            drop(access);
            if let Ok(mut active) = self.0.access.try_write() {
                if matches!(active.route, Route::Blocked) {
                    let policy = active.policy.clone();
                    active.activate(&self.0.store, policy).await;
                }
            }
            access = self.0.access.clone().read_owned().await;
        }
        access
    }

    /// Fetch NZB and torrent descriptors under the very same policy as the payload.
    pub async fn fetch(&self, url: &str) -> io::Result<Vec<u8>> {
        let access = self.acquire().await;
        fetch(access.http()?, url, 16 * 1024 * 1024).await
    }
}

async fn fetch(client: &reqwest::Client, url: &str, limit: usize) -> io::Result<Vec<u8>> {
    let mut response = client
        .get(url)
        .send()
        .await
        .and_then(reqwest::Response::error_for_status)
        .map_err(|_| io::Error::other("download request failed"))?;
    let mut data = Vec::new();
    while let Some(chunk) = response
        .chunk()
        .await
        .map_err(|_| io::Error::other("download read failed"))?
    {
        if chunk.len() > limit - data.len() {
            return Err(io::Error::other("response too large"));
        }
        data.extend_from_slice(&chunk);
    }
    Ok(data)
}

#[cfg(test)]
mod tests;
