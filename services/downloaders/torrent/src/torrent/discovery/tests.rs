use super::*;

const HASH: &str = "0123456789abcdef0123456789abcdef01234567";

fn routes(dht: bool) -> Routes {
    Routes {
        host: "test.invalid".into(),
        dht,
    }
}

fn torrent(private: bool) -> Vec<u8> {
    let mut bytes = b"d8:announce32:udp://tracker.test:6969/announce4:infod6:lengthi1e4:name1:x12:piece lengthi16384e6:pieces20:01234567890123456789".to_vec();
    if private {
        bytes.extend_from_slice(b"7:privatei1e")
    }
    bytes.extend_from_slice(b"ee");
    bytes
}

#[test]
fn trackers_and_names_cannot_smuggle_native_udp_into_rqbit() {
    let magnet=format!("magnet:?xt=urn:btih:{HASH}&dn=a%26tr%3Dudp%3A%2F%2Fescape.test%3A2&tr=UDP://tracker.test:6969/announce&tr=https%3A%2F%2Fhttp.test%2Ft%3Fkey%3D1%26tr%3Dudp%3A%2F%2Fescape.test%3A2&so=0-2&tr=file:///tmp/ignored");
    let safe = routes(true).magnet(&magnet).unwrap();
    let parsed = librqbit::Magnet::parse(&safe).unwrap();
    assert_eq!(parsed.as_id20().unwrap().as_string(), HASH);
    assert_eq!(parsed.get_select_only(), Some(vec![0, 1, 2]));
    assert_eq!(parsed.name.as_deref(), Some("a&tr=udp://escape.test:2"));
    assert_eq!(parsed.trackers.len(), 2);
    assert!(parsed.trackers[0].starts_with("http://test.invalid/udp/"));
    assert_eq!(
        parsed.trackers[1],
        "https://http.test/t?key=1&tr=udp://escape.test:2"
    );
    assert!(routes(true)
        .magnet(&format!("{magnet}&so=1-999999999"))
        .is_err());
    assert!(routes(true).magnet("https://example.org").is_err());
}

#[test]
fn info_bytes_are_unchanged_and_private_torrents_never_go_to_dht() {
    for private in [true, false] {
        let bytes = torrent(private);
        let rewritten = routes(true).torrent(&bytes).unwrap();
        let original = librqbit::torrent_from_bytes(&bytes).unwrap();
        let safe = librqbit::torrent_from_bytes(&rewritten).unwrap();
        assert_eq!(safe.info_hash, original.info_hash);
        assert_eq!(safe.info.raw_bytes.0, original.info.raw_bytes.0);
        let trackers: Vec<_> = safe
            .iter_announce()
            .map(|b| std::str::from_utf8(b.0).unwrap())
            .collect();
        assert!(trackers[0].starts_with("http://test.invalid/udp/"));
        assert_eq!(trackers.contains(&"http://test.invalid/dht"), !private);
        assert_eq!(trackers.len(), if private { 1 } else { 2 });
    }
}

#[test]
fn trackerless_magnets_are_rejected_when_discovery_is_disabled() {
    let uri = format!("magnet:?xt=urn:btih:{HASH}");
    assert!(routes(false).magnet(&uri).is_err());
    let safe = routes(true).magnet(&uri).unwrap();
    assert_eq!(
        librqbit::Magnet::parse(&safe).unwrap().trackers,
        ["http://test.invalid/dht"]
    );
    assert!(routes(true).torrent(b"not metainfo").is_err());
}

#[test]
fn replies_are_compact_for_both_ip_families() {
    let v4: SocketAddr = "192.0.2.1:1234".parse().unwrap();
    let v6: SocketAddr = "[2001:db8::1]:2345".parse().unwrap();
    let wire = reply(30, [v4, v6]).unwrap();
    assert!(wire.starts_with(b"d8:intervali30e5:peers6:\xc0\x00\x02\x01\x04\xd26:peers618:"));
    assert!(wire.ends_with(b"\x01\x09\x29e"));
}
