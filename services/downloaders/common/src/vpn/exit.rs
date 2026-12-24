//! The public exit address belongs to a single protected route. A status read
//! is always local, even when the external address service is unavailable.
use super::{fetch, Proxy};
use serde::Deserialize;
use std::{future::Future, net::IpAddr, sync::Arc, time::Duration};
use tokio::{
    sync::watch,
    task::JoinHandle,
    time::{timeout, Instant},
};

const REFRESH: Duration = Duration::from_secs(300);
const RETRY: Duration = Duration::from_secs(60);
const CHECK_LINK: Duration = Duration::from_secs(1);

#[derive(Clone, Copy, Default, PartialEq, Eq, Debug)]
pub(super) struct Snapshot {
    pub ip: Option<IpAddr>,
    pub checking: bool,
}

pub(super) struct ExitMonitor {
    current: watch::Receiver<Snapshot>,
    task: JoinHandle<()>,
}

impl Drop for ExitMonitor {
    fn drop(&mut self) {
        self.task.abort();
    }
}

impl ExitMonitor {
    // Only Route::Protected can construct this. The same SOCKS-only HTTP
    // client used to fetch jobs owns DNS and TLS. No host network fallback.
    pub(super) fn start(proxy: &Arc<Proxy>, http: &reqwest::Client) -> Self {
        let proxy = Arc::downgrade(proxy);
        let http = http.clone();
        let (tx, current) = watch::channel(Snapshot::default());
        let task = tokio::spawn(async move {
            monitor(
                tx,
                || proxy.upgrade().is_some_and(|p| p.connected()),
                || probe(&http),
                CHECK_LINK,
                REFRESH,
                RETRY,
            )
            .await
        });
        Self { current, task }
    }

    pub(super) fn snapshot(&self) -> Snapshot {
        *self.current.borrow()
    }
}

#[derive(Deserialize)]
struct Address {
    ip: IpAddr,
}

async fn probe(http: &reqwest::Client) -> Option<IpAddr> {
    let bytes = timeout(
        Duration::from_secs(20),
        fetch(http, "https://api64.ipify.org?format=json", 256),
    )
    .await
    .ok()?
    .ok()?;
    serde_json::from_slice::<Address>(&bytes).ok().map(|a| a.ip)
}

async fn monitor<F: Future<Output = Option<IpAddr>>>(
    tx: watch::Sender<Snapshot>,
    connected: impl Fn() -> bool,
    check: impl Fn() -> F,
    link_interval: Duration,
    refresh: Duration,
    retry: Duration,
) {
    let mut due = Instant::now();
    loop {
        if !connected() {
            if *tx.borrow() != Snapshot::default() {
                tx.send_replace(Snapshot::default());
            }
            due = Instant::now();
        } else if Instant::now() >= due {
            tx.send_modify(|s| s.checking = true);
            // Drop an in-flight request if the handshake expires. Never
            // publish an address obtained before a disconnect.
            let request = check();
            tokio::pin!(request);
            let ip = loop {
                tokio::select! {
                    answer = &mut request => break answer,
                    _ = tokio::time::sleep(link_interval) => {
                        if !connected() { break None; }
                    }
                }
            };
            if !connected() {
                tx.send_replace(Snapshot::default());
                due = Instant::now();
            } else {
                tx.send_replace(Snapshot {
                    ip,
                    checking: false,
                });
                due = Instant::now() + if ip.is_some() { refresh } else { retry };
            }
        }
        tokio::time::sleep(link_interval).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

    #[tokio::test]
    async fn cached_per_tunnel_refreshes_without_readers_and_expires_on_disconnect() {
        let online = Arc::new(AtomicBool::new(false));
        let requests = Arc::new(AtomicUsize::new(0));
        let (tx, mut rx) = watch::channel(Snapshot::default());
        let ready = online.clone();
        let count = requests.clone();
        let ip: IpAddr = "203.0.113.12".parse().unwrap();
        let task = tokio::spawn(monitor(
            tx,
            move || ready.load(Ordering::SeqCst),
            move || {
                let call = count.fetch_add(1, Ordering::SeqCst);
                std::future::ready((call != 1).then_some(ip))
            },
            Duration::from_millis(4),
            Duration::from_millis(100),
            Duration::from_millis(40),
        ));
        tokio::time::sleep(Duration::from_millis(16)).await;
        assert_eq!(requests.load(Ordering::SeqCst), 0);
        online.store(true, Ordering::SeqCst);
        let wait = Duration::from_secs(2);
        timeout(wait, rx.wait_for(|s| s.ip == Some(ip)))
            .await
            .unwrap()
            .unwrap();
        for _ in 0..100 {
            assert_eq!(rx.borrow().ip, Some(ip));
        }
        assert_eq!(requests.load(Ordering::SeqCst), 1);
        timeout(wait, rx.wait_for(|s| s.ip.is_none() && !s.checking))
            .await
            .unwrap()
            .unwrap();
        assert_eq!(requests.load(Ordering::SeqCst), 2);
        timeout(wait, rx.wait_for(|s| s.ip == Some(ip)))
            .await
            .unwrap()
            .unwrap();
        online.store(false, Ordering::SeqCst);
        timeout(wait, rx.wait_for(|s| *s == Snapshot::default()))
            .await
            .unwrap()
            .unwrap();
        online.store(true, Ordering::SeqCst);
        timeout(wait, rx.wait_for(|s| s.ip == Some(ip)))
            .await
            .unwrap()
            .unwrap();
        assert_eq!(requests.load(Ordering::SeqCst), 4);
        task.abort();
    }
}
