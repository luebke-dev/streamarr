//! Descriptor URLs originate at indexers. Check each hop before sending it.
//! The connector (or the tunnel's SOCKS server) uses the checked DNS answers
//! directly. A second lookup would make the address check meaningless.
use reqwest::{
    dns::{Addrs, Name, Resolve, Resolving},
    header::LOCATION,
    Client, StatusCode, Url,
};
use std::{
    io,
    net::{IpAddr, SocketAddr},
    time::Duration,
};

const MAX_REDIRECTS: usize = 5;

fn denied() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, "invalid download destination")
}

fn unavailable() -> io::Error {
    io::Error::other("download request failed")
}

fn public(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(ip) => {
            let [a, b, c, _] = ip.octets();
            a != 0
                && a < 224
                && !ip.is_private()
                && !ip.is_loopback()
                && !ip.is_link_local()
                && !ip.is_documentation()
                && !matches!(
                    (a, b, c),
                    (100, 64..=127, _) | (192, 0, 0) | (192, 88, 99) | (198, 18..=19, _)
                )
        }
        IpAddr::V6(ip) => {
            // Global unicast only. Excludes mapped IPv4, translation and local addresses.
            let [a, b, ..] = ip.segments();
            (0x2000..=0x3fff).contains(&a)
                && !matches!(
                    (a, b),
                    (0x2001, 0..=0x1ff | 0xdb8) | (0x2002, _) | (0x3fff, 0..=0xfff)
                )
        }
    }
}

pub(super) fn check_peers(peers: &[SocketAddr]) -> io::Result<()> {
    if peers.is_empty() || peers.iter().any(|addr| !public(addr.ip())) {
        return Err(denied());
    }
    Ok(())
}

pub(super) struct PublicResolver;

impl Resolve for PublicResolver {
    fn resolve(&self, name: Name) -> Resolving {
        Box::pin(async move {
            let peers: Vec<_> = tokio::net::lookup_host((name.as_str(), 0)).await?.collect();
            check_peers(&peers)?;
            Ok(Box::new(peers.into_iter()) as Addrs)
        })
    }
}

pub(super) fn destination(url: Url) -> io::Result<Url> {
    let host = url.host_str().ok_or_else(denied)?;
    if url.scheme() != "https"
        || !url.username().is_empty()
        || url.password().is_some()
        || url.port() == Some(0)
    {
        return Err(denied());
    }
    // Literal IPs bypass the connector's DNS resolver.
    let bare = host.trim_matches(['[', ']']).trim_end_matches('.');
    if let Ok(ip) = bare.parse::<IpAddr>() {
        if !public(ip) {
            return Err(denied());
        }
    } else if !bare.contains('.')
        || [
            ".localhost",
            ".local",
            ".internal",
            ".invalid",
            ".home.arpa",
        ]
        .iter()
        .any(|suffix| bare.ends_with(suffix))
    {
        return Err(denied());
    }
    Ok(url)
}

pub(super) async fn fetch(client: &Client, url: &str, limit: usize) -> io::Result<Vec<u8>> {
    let initial = Url::parse(url).map_err(|_| denied())?;
    tokio::time::timeout(Duration::from_secs(60), follow(client, initial, limit))
        .await
        .map_err(|_| io::ErrorKind::TimedOut)?
}

async fn follow(client: &Client, mut url: Url, limit: usize) -> io::Result<Vec<u8>> {
    for _ in 0..=MAX_REDIRECTS {
        let target = destination(url)?;
        let mut response = client.get(target).send().await.map_err(|_| unavailable())?;
        if matches!(
            response.status(),
            StatusCode::MOVED_PERMANENTLY
                | StatusCode::FOUND
                | StatusCode::SEE_OTHER
                | StatusCode::TEMPORARY_REDIRECT
                | StatusCode::PERMANENT_REDIRECT
        ) {
            let location = response
                .headers()
                .get(LOCATION)
                .and_then(|value| value.to_str().ok())
                .ok_or_else(denied)?;
            url = response.url().join(location).map_err(|_| denied())?;
            continue;
        }
        if matches!(response.status(), StatusCode::NOT_FOUND | StatusCode::GONE) {
            return Err(io::ErrorKind::NotFound.into());
        }
        if !response.status().is_success() {
            return Err(unavailable());
        }
        if response
            .content_length()
            .is_some_and(|size| size > limit as u64)
        {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let mut data = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| unavailable())? {
            if chunk.len() > limit - data.len() {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "response too large",
                ));
            }
            data.extend_from_slice(&chunk);
        }
        return Ok(data);
    }
    Err(denied())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn each_resolved_redirect_requires_an_eligible_https_destination() {
        let base = destination(Url::parse("https://indexer.example/item").unwrap()).unwrap();
        for location in [
            "http://indexer.example/file",
            "https://user:pass@indexer.example/file",
            "//localhost/file",
            "https://host.local./file",
            "https://127.0.0.1/file",
            "https://[::1]/file",
            "https://[::ffff:127.0.0.1]/file",
        ] {
            assert!(destination(base.join(location).unwrap()).is_err());
        }
        for location in ["/other", "https://cdn.example:8443/path"] {
            assert!(destination(base.join(location).unwrap()).is_ok());
        }
    }

    #[test]
    fn mixed_dns_answers_fail_closed() {
        let a = "93.184.216.34:443".parse().unwrap();
        let b = "[2606:2800:220:1:248:1893:25c8:1946]:443".parse().unwrap();
        assert!(check_peers(&[a, b]).is_ok());
        assert!(check_peers(&[]).is_err());
        for private in [
            "0.0.0.0:80",
            "10.0.0.1:443",
            "169.254.1.1:443",
            "100.64.0.1:443",
            "[fd00::1]:443",
            "[fe80::1]:443",
            "[2001:db8::1]:443",
        ] {
            assert!(check_peers(&[a, private.parse().unwrap(), b]).is_err());
        }
    }
}
