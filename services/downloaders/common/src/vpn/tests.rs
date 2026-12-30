use super::{profile::Profile, *};
use base64::{engine::general_purpose::STANDARD, Engine};
use boringtun::x25519::{PublicKey, StaticSecret};
use hickory_proto::{
    op::{Message, MessageType},
    rr::{rdata::A, RData, Record},
};
use ring::aead::{Aad, Nonce};
use std::net::{Ipv4Addr, SocketAddr};
use std::sync::atomic::{AtomicBool, Ordering};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, UdpSocket},
};
use uuid::Uuid;

type TestNetwork = Network<()>;
fn key(n: u8) -> String {
    STANDARD.encode([n; 32])
}

fn config(local: u8, peer: u8, addr: &str, endpoint: SocketAddr) -> String {
    let public = PublicKey::from(&StaticSecret::from([peer; 32]));
    format!(
        "[Interface]\nPrivateKey = {}\nAddress = {addr}/32\nDNS = 198.51.100.10\n\
            [Peer]\nPublicKey = {}\nPresharedKey = {}\nEndpoint = {endpoint}\n\
            AllowedIPs = 0.0.0.0/0, ::/0 # no bypass\nPersistentKeepalive = 25\n",
        key(local),
        STANDARD.encode(public.as_bytes()),
        key(17)
    )
}

fn seal(auth: &ServiceAuth, text: &str) -> Vec<u8> {
    let mut buffer = Vec::from(text.as_bytes());
    let mut nonce = [0u8; 12];
    nonce.copy_from_slice(&Uuid::new_v4().as_bytes()[..12]);
    auth.profile_key()
        .seal_in_place_append_tag(
            Nonce::assume_unique_for_key(nonce),
            Aad::empty(),
            &mut buffer,
        )
        .unwrap();
    [nonce.to_vec(), buffer].concat()
}

fn auth() -> ServiceAuth {
    ServiceAuth::new("torrent", "test only").unwrap()
}
fn memory() -> Arc<Mutex<Connection>> {
    Arc::new(Mutex::new(Connection::open_in_memory().unwrap()))
}

async fn enabled(text: &str, dir: &tempfile::TempDir) -> (TestNetwork, Arc<Mutex<Connection>>) {
    let conn = Arc::new(Mutex::new(
        Connection::open(dir.path().join("jobs.db")).unwrap(),
    ));
    let store = Store::open(conn.clone(), &auth()).unwrap();
    store
        .save(&Policy {
            enabled: true,
            sealed: Some(seal(&auth(), text)),
        })
        .unwrap();
    (Network::open(conn.clone(), &auth()).await.unwrap(), conn)
}

#[derive(Default)]
struct Reconnectable {
    retired: Arc<AtomicBool>,
}

impl Resources for Reconnectable {
    const RECONNECT_STALE_TUNNEL: bool = true;

    async fn shutdown(&mut self) {
        self.retired.store(true, Ordering::Release);
    }
}

#[tokio::test]
async fn silent_tunnel_recovers_only_when_idle_without_a_direct_route() {
    // Drop the first handshake. Start the peer only on the replacement route.
    let sink = UdpSocket::bind("127.0.0.1:0").await.unwrap();
    let endpoint = sink.local_addr().unwrap();
    let text = config(1, 2, "192.0.2.2", endpoint);
    let db = memory();
    Store::open(db.clone(), &auth())
        .unwrap()
        .save(&Policy {
            enabled: true,
            sealed: Some(seal(&auth(), &text)),
        })
        .unwrap();
    let net = Network::<Reconnectable>::open(db, &auth()).await.unwrap();
    let mut packet = [0; 2048];
    timeout(Duration::from_secs(2), sink.recv_from(&mut packet))
        .await
        .unwrap()
        .unwrap();
    net.0.access.write().await.last_attempt -= tunnel::STALE;
    let held = net.0.access.clone().read_owned().await;
    let retired = held.resources.retired.clone();
    let generation = held.generation();
    let old = held.dialer();
    assert_eq!(net.acquire().await.generation(), generation);
    assert!(!retired.load(Ordering::Acquire));
    drop(held);

    let next = net.acquire().await;
    assert!(retired.load(Ordering::Acquire));
    assert_eq!(next.generation(), generation + 1);
    assert!(next.proxy().is_err());
    assert!(matches!(next.dialer(), Dialer::Protected(_)));
    assert!(old.connect("127.0.0.1", 119, Duration::ZERO).await.is_err());
    drop(next);
    assert_eq!(net.acquire().await.generation(), generation + 1);
    let (_, client) = timeout(Duration::from_secs(2), sink.recv_from(&mut packet))
        .await
        .unwrap()
        .unwrap();
    let mut peer = Profile::parse(&config(2, 1, "198.51.100.10", client)).unwrap();
    peer.listen_port = endpoint.port();
    drop(sink);
    let server = Tunnel::start(peer).await.unwrap();
    timeout(Duration::from_secs(3), async {
        while !server.connected() || !net.acquire().await.ready() {
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap();
    // An old but healthy tunnel is not a candidate for periodic rotation.
    net.0.access.write().await.last_attempt -= tunnel::STALE;
    assert_eq!(net.acquire().await.generation(), generation + 1);
}

#[test]
fn rejects_split_routes_multiple_peers_scripts_and_host_dns() {
    let cfg = config(1, 2, "192.0.2.2", "127.0.0.1:51820".parse().unwrap());
    assert!(Profile::parse(&cfg).is_ok());
    assert!(Profile::parse(&cfg.replace("192.0.2.2/32", "192.0.2.2/32, 2001:db8::1/128")).is_ok());
    let private_line = format!("PrivateKey = {}", key(1));
    for bad in [
        cfg.replace("127.0.0.1", "vpn.example"),
        cfg.replace("198.51.100.10", "dns.example"),
        cfg.replace("DNS = 198.51.100.10", ""),
        cfg.replace("0.0.0.0/0", "10.0.0.0/8"),
        cfg.replace("0.0.0.0/0, ", ""),
        cfg.replace("PrivateKey", "PostUp"),
        cfg.replace(&private_line, &format!("{private_line}\n{private_line}")),
        cfg.replace(&key(1), "invalid"),
        format!("{cfg}\n[Peer]"),
        format!("{cfg}\nPostDown=ignored"),
    ] {
        assert!(Profile::parse(&bad).is_err());
    }
}

#[tokio::test]
async fn restarted_unavailable_missing_or_damaged_profiles_never_contact_a_direct_target() {
    let target = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = target.local_addr().unwrap();
    let unreachable = UdpSocket::bind("127.0.0.1:0").await.unwrap();
    let cfg = config(1, 2, "192.0.2.2", unreachable.local_addr().unwrap());
    let dir = tempfile::tempdir().unwrap();
    let (vpn, conn) = enabled(&cfg, &dir).await;
    let url = format!("http://{addr}/test.nzb");
    for net in [
        vpn,
        TestNetwork::open(conn.clone(), &auth()).await.unwrap(),
        TestNetwork::open(
            conn.clone(),
            &ServiceAuth::new("usenet", "test only").unwrap(),
        )
        .await
        .unwrap(),
        TestNetwork::open(
            conn.clone(),
            &ServiceAuth::new("usenet", "rotated").unwrap(),
        )
        .await
        .unwrap(),
    ] {
        assert!(!net.acquire().await.ready());
        assert!(net.fetch(&url).await.is_err());
        assert!(net
            .acquire()
            .await
            .dialer()
            .connect("127.0.0.1", addr.port(), Duration::from_secs(1))
            .await
            .is_err());
    }
    for sql in [
        "UPDATE wireguard_policy SET record=x'00'",
        "DELETE FROM wireguard_policy",
        "DROP TABLE wireguard_policy",
    ] {
        conn.lock().unwrap().execute_batch(sql).unwrap();
        let net = TestNetwork::open(conn.clone(), &auth()).await.unwrap();
        assert!(!net.acquire().await.ready());
        assert!(net.fetch(&url).await.is_err());
    }
    assert!(timeout(Duration::from_millis(100), target.accept())
        .await
        .is_err());
    let plain = TestNetwork::open(memory(), &auth()).await.unwrap();
    let _stream = plain
        .acquire()
        .await
        .dialer()
        .connect("127.0.0.1", addr.port(), Duration::from_secs(1))
        .await
        .unwrap();
    timeout(Duration::from_secs(1), target.accept())
        .await
        .unwrap()
        .unwrap();
}

// Both peers use temporary keys. The only host network traffic in this test
// is to a two-way loopback relay that can black-hole the encrypted packets.
#[tokio::test]
async fn tunnel_carries_dns_http_nntp_and_udp_without_fallback() {
    timeout(Duration::from_secs(18), round_trip())
        .await
        .expect("test timed out");
}
async fn round_trip() {
    let relay = UdpSocket::bind("127.0.0.1:0").await.unwrap();
    let endpoint = relay.local_addr().unwrap();
    let drop_frames = Arc::new(AtomicBool::new(false));
    let cut = drop_frames.clone();
    let receiver = tokio::spawn(async move {
        let mut buf = vec![0; 65535];
        let mut one = None;
        let mut two = None;
        let mut pending = None;
        loop {
            let (len, src) = relay.recv_from(&mut buf).await.unwrap();
            if cut.load(Ordering::Acquire) {
                continue;
            }
            if one.is_none() {
                one = Some(src);
                pending = Some(buf[..len].to_vec());
                continue;
            }
            if Some(src) != one && two.is_none() {
                two = Some(src);
                relay.send_to(&pending.take().unwrap(), src).await.unwrap();
            }
            if let Some(dst) = if Some(src) == one { two } else { one } {
                relay.send_to(&buf[..len], dst).await.unwrap();
            }
        }
    });
    let server = Tunnel::start(Profile::parse(&config(2, 1, "198.51.100.10", endpoint)).unwrap())
        .await
        .unwrap();
    let dir = tempfile::tempdir().unwrap();
    let (client, _) = enabled(&config(1, 2, "192.0.2.2", endpoint), &dir).await;
    while !server.connected() || !client.acquire().await.ready() {
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    let ip = Ipv4Addr::new(198, 51, 100, 10);
    let net = server.net(ip.into()).unwrap();
    let dns = net.udp_bind((ip, 53).into()).await.unwrap();
    let resolved = Arc::new(tokio::sync::Notify::new());
    let lookup = resolved.clone();
    let resolver = tokio::spawn(async move {
        let mut buf = [0; 512];
        loop {
            let (n, from) = dns.recv_from(&mut buf).await.unwrap();
            let mut query = Message::from_vec(&buf[..n]).unwrap();
            let host = query.query().unwrap().name().clone();
            if host.to_ascii().trim_end_matches('.') == "tracker.test" {
                lookup.notify_one();
            }
            assert!(matches!(
                host.to_ascii().trim_end_matches('.'),
                "news.test" | "tracker.test"
            ));
            query
                .set_message_type(MessageType::Response)
                .add_answer(Record::from_rdata(host, 30, RData::A(A(ip))));
            dns.send_to(&query.to_vec().unwrap(), from).await.unwrap();
        }
    });
    // Descriptor requests must reject the tunnel's reserved address before
    // connecting, even when the name itself and the scheme look legitimate.
    let mut https = net.tcp_bind((ip, 443).into()).await.unwrap();
    assert!(client.fetch("https://tracker.test/file.nzb").await.is_err());
    timeout(Duration::from_secs(1), resolved.notified())
        .await
        .unwrap();
    assert!(timeout(Duration::from_millis(100), https.accept())
        .await
        .is_err());

    // The ordinary tracker transport is separate from descriptor policy.
    let mut http = net.tcp_bind((ip, 80).into()).await.unwrap();
    let web = tokio::spawn(async move {
        let (mut con, addr) = http.accept().await.unwrap();
        assert_eq!(addr.ip().to_string(), "192.0.2.2");
        let mut buf = [0; 512];
        let n = con.read(&mut buf).await.unwrap();
        assert!(buf[..n].starts_with(b"GET /file.nzb "));
        con.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\ntest")
            .await
            .unwrap();
        tokio::time::sleep(Duration::from_millis(250)).await;
    });
    let mut stream = client
        .acquire()
        .await
        .proxy()
        .unwrap()
        .unwrap()
        .connect("tracker.test", 80)
        .await
        .unwrap();
    stream
        .write_all(b"GET /file.nzb HTTP/1.1\r\nHost: tracker.test\r\n\r\n")
        .await
        .unwrap();
    let mut response = vec![0; 128];
    let n = stream.read(&mut response).await.unwrap();
    assert!(response[..n].ends_with(b"test"));
    web.await.unwrap();

    // The test-side smoltcp listener has a one-SYN backlog.
    let mut listeners = Vec::new();
    for port in 119..123 {
        listeners.push(net.tcp_bind((ip, port).into()).await.unwrap());
    }
    let news = tokio::spawn(async move {
        let mut senders = tokio::task::JoinSet::new();
        for mut listener in listeners {
            senders.spawn(async move {
                let (mut con, _) = listener.accept().await.unwrap();
                let mut line = [0; 6];
                con.read_exact(&mut line).await.unwrap();
                assert_eq!(&line, b"BODY\r\n");
                con.write_all(&vec![42; 512 * 1024]).await.unwrap();
                assert_eq!(con.read_u8().await.unwrap(), 1);
            });
        }
        while let Some(result) = senders.join_next().await {
            result.unwrap();
        }
    });
    let mut tasks = tokio::task::JoinSet::new();
    for port in 119..123 {
        let dialer = client.acquire().await.dialer();
        tasks.spawn(async move {
            let mut con = dialer
                .connect("news.test", port, Duration::from_secs(4))
                .await
                .unwrap();
            con.write_all(b"BODY\r\n").await.unwrap();
            let mut payload = vec![0; 512 * 1024];
            con.read_exact(&mut payload).await.unwrap();
            assert!(payload.iter().all(|&b| b == 42));
            con.write_u8(1).await.unwrap();
        });
    }
    while let Some(result) = tasks.join_next().await {
        result.unwrap();
    }
    news.await.unwrap();
    let tunnel = client.acquire().await.proxy().unwrap().unwrap().tunnel();
    let sock = tunnel.udp(true).await.unwrap();
    let peer = net.udp_bind((ip, 7777).into()).await.unwrap();
    let mut data = [0; 512];
    for drop in [false, true, false] {
        drop_frames.store(drop, Ordering::Release);
        sock.send_to(b"tracker", (ip, 7777).into()).await.unwrap();
        let read = timeout(Duration::from_millis(350), peer.recv_from(&mut data)).await;
        if drop {
            assert!(read.is_err());
            // Even while a previous handshake is still fresh, direct requests
            // are forbidden, including destinations reachable on the host.
            let target = TcpListener::bind("127.0.0.1:0").await.unwrap();
            assert!(client
                .fetch(&format!("http://{}/file", target.local_addr().unwrap()))
                .await
                .is_err());
            assert!(timeout(Duration::from_millis(100), target.accept())
                .await
                .is_err());
        } else {
            let (size, _) = read.unwrap().unwrap();
            assert_eq!(&data[..size], b"tracker");
        }
    }
    assert!(tunnel.stats().received > 1024 * 1024);
    resolver.abort();
    receiver.abort();
}
async fn put(network: &TestNetwork, data: serde_json::Value) -> (axum::http::StatusCode, String) {
    use axum::{
        body::{to_bytes, Body},
        http::Request,
    };
    use tower::ServiceExt;

    let response = network
        .private_routes()
        .oneshot(
            Request::put("/api/wireguard")
                .header("Content-Type", "application/json")
                .body(Body::from(data.to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let code = response.status();
    let bytes = to_bytes(response.into_body(), 4096).await.unwrap();
    (code, String::from_utf8(bytes.to_vec()).unwrap())
}

#[tokio::test]
async fn profile_changes_require_idle_transfers_unique_devices_and_explicit_opt_out() {
    use axum::http::StatusCode;
    use serde_json::json;

    let sink = UdpSocket::bind("127.0.0.1:0").await.unwrap();
    let text = config(7, 18, "192.0.2.2", sink.local_addr().unwrap());
    let other = ServiceAuth::new("usenet", "test only").unwrap();
    let db = memory();
    let net = TestNetwork::open(db.clone(), &auth()).await.unwrap();
    let service = TestNetwork::open(memory(), &other).await.unwrap();
    let (ok, us) = put(
        &service,
        json!({"enabled":true, "sealed":STANDARD.encode(seal(&other,&text))}),
    )
    .await;
    assert_eq!(ok, StatusCode::OK);
    let status: serde_json::Value = serde_json::from_str(&us).unwrap();
    let device = status["device_id"].as_str().unwrap();
    assert!(!us.contains(&key(7)) && !us.contains(&key(17)));
    let enable = json!({"enabled":true,"sealed":STANDARD.encode(seal(&auth(),&text))});
    let mut third = enable.clone();
    third["other_device_id"] = json!("unrelated");
    third["other_device_ids"] = json!([device]);
    assert_eq!(
        put(&net, third).await,
        (StatusCode::UNPROCESSABLE_ENTITY, "duplicate_device".into())
    );
    let mut same_device = enable.clone();
    same_device["other_device_id"] = json!(device);
    assert_eq!(
        put(&net, same_device).await,
        (StatusCode::UNPROCESSABLE_ENTITY, "duplicate_device".into())
    );
    assert_eq!(
        put(
            &net,
            json!({"enabled":true,"sealed":STANDARD.encode(seal(&other,&text))})
        )
        .await,
        (
            StatusCode::UNPROCESSABLE_ENTITY,
            "unreadable_profile".into()
        )
    );
    assert!(net.acquire().await.proxy().unwrap().is_none());

    let lease = net.acquire().await;
    assert_eq!(
        put(&net, enable.clone()).await,
        (StatusCode::CONFLICT, "busy".into())
    );
    drop(lease);
    drop(service);
    let (ok, body) = put(&net, enable).await;
    assert_eq!(ok, StatusCode::OK);
    assert!(!body.contains("sealed") && !body.contains(&key(7)));
    assert!(!net.acquire().await.ready());
    for req in [
        json!({"enabled":false}),
        json!({"enabled":false,"remove":true}),
    ] {
        assert_eq!(
            put(&net, req).await,
            (StatusCode::UNPROCESSABLE_ENTITY, "confirm_direct".into())
        );
        assert!(!net.acquire().await.ready());
    }
    let off = json!({"enabled":false,"confirm_direct":true});
    assert_eq!(put(&net, off).await.0, StatusCode::OK);
    assert!(net.acquire().await.proxy().unwrap().is_none());
    assert_eq!(put(&net, json!({"enabled":true})).await.0, StatusCode::OK);
    assert!(!net.acquire().await.ready());
    let remove = json!({"enabled":false,"confirm_direct":true,"remove":true});
    assert_eq!(put(&net, remove).await.0, StatusCode::OK);
    drop(net);
    let reopened = TestNetwork::open(db, &auth()).await.unwrap();
    assert_eq!(
        put(&reopened, json!({"enabled":true})).await,
        (StatusCode::UNPROCESSABLE_ENTITY, "profile_required".into())
    );
    assert!(reopened.acquire().await.proxy().unwrap().is_none());
}
