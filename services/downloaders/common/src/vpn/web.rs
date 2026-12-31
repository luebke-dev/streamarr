//! Descriptor URLs originate at indexers. Check each hop before sending it.
//! The connector (or the tunnel's SOCKS server) uses the checked DNS answers
//! directly. A second lookup would make the address check meaningless.
use axum::{response::IntoResponse, Json};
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

/// Keep provider URLs, response bodies and credentials out of the service API.
#[derive(Debug, PartialEq, Eq)]
pub enum DescriptorError {
    Offline,
    InvalidUrl,
    TooLarge,
    Timeout,
    Connection,
    Read,
    Upstream(StatusCode),
}

impl DescriptorError {
    fn code(&self) -> &'static str {
        match self {
            Self::Offline => "vpn_offline",
            Self::InvalidUrl => "invalid_url",
            Self::TooLarge => "too_large",
            Self::Timeout => "timeout",
            Self::Connection => "connection",
            Self::Read => "read",
            Self::Upstream(_) => "upstream",
        }
    }

    fn from_request(error: reqwest::Error) -> Self {
        if error.is_timeout() {
            Self::Timeout
        } else if error.is_body() || error.is_decode() {
            Self::Read
        } else {
            Self::Connection
        }
    }
}

impl std::fmt::Display for DescriptorError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Upstream(status) => write!(f, "Indexer HTTP {}", status.as_u16()),
            _ => write!(f, "Descriptor request failed ({})", self.code()),
        }
    }
}

impl std::error::Error for DescriptorError {}

impl IntoResponse for DescriptorError {
    fn into_response(self) -> axum::response::Response {
        let status = match self {
            Self::InvalidUrl
            | Self::TooLarge
            | Self::Upstream(StatusCode::NOT_FOUND | StatusCode::GONE) => StatusCode::BAD_REQUEST,
            _ => StatusCode::SERVICE_UNAVAILABLE,
        };
        let mut body =
            serde_json::json!({"error": self.to_string(), "descriptor_error": self.code()});
        if let Self::Upstream(code) = self {
            body["source_status"] = code.as_u16().into();
        }
        (status, Json(body)).into_response()
    }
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

pub(super) async fn fetch(
    client: &Client,
    url: &str,
    limit: usize,
) -> Result<Vec<u8>, DescriptorError> {
    let initial = Url::parse(url).map_err(|_| DescriptorError::InvalidUrl)?;
    tokio::time::timeout(Duration::from_secs(60), follow(client, initial, limit))
        .await
        .map_err(|_| DescriptorError::Timeout)?
}

async fn follow(client: &Client, mut url: Url, limit: usize) -> Result<Vec<u8>, DescriptorError> {
    for _ in 0..=MAX_REDIRECTS {
        let target = destination(url).map_err(|_| DescriptorError::InvalidUrl)?;
        let mut response = client
            .get(target)
            .send()
            .await
            .map_err(DescriptorError::from_request)?;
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
                .ok_or(DescriptorError::InvalidUrl)?;
            url = response
                .url()
                .join(location)
                .map_err(|_| DescriptorError::InvalidUrl)?;
            continue;
        }
        if !response.status().is_success() {
            return Err(DescriptorError::Upstream(response.status()));
        }
        if response
            .content_length()
            .is_some_and(|size| size > limit as u64)
        {
            return Err(DescriptorError::TooLarge);
        }
        let mut data = Vec::new();
        while let Some(chunk) = response
            .chunk()
            .await
            .map_err(DescriptorError::from_request)?
        {
            if chunk.len() > limit - data.len() {
                return Err(DescriptorError::TooLarge);
            }
            data.extend_from_slice(&chunk);
        }
        return Ok(data);
    }
    Err(DescriptorError::InvalidUrl)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn descriptor_failures_identify_the_failing_hop_without_leaking_a_link() {
        use DescriptorError::*;
        use StatusCode as Http;

        for (error, expected, code, source) in [
            (Offline, Http::SERVICE_UNAVAILABLE, "vpn_offline", None),
            (Timeout, Http::SERVICE_UNAVAILABLE, "timeout", None),
            (Connection, Http::SERVICE_UNAVAILABLE, "connection", None),
            (Read, Http::SERVICE_UNAVAILABLE, "read", None),
            (
                Upstream(Http::FORBIDDEN),
                Http::SERVICE_UNAVAILABLE,
                "upstream",
                Some(403),
            ),
            (
                Upstream(Http::TOO_MANY_REQUESTS),
                Http::SERVICE_UNAVAILABLE,
                "upstream",
                Some(429),
            ),
            (
                Upstream(Http::NOT_FOUND),
                Http::BAD_REQUEST,
                "upstream",
                Some(404),
            ),
            (
                Upstream(Http::GONE),
                Http::BAD_REQUEST,
                "upstream",
                Some(410),
            ),
            (TooLarge, Http::BAD_REQUEST, "too_large", None),
            (InvalidUrl, Http::BAD_REQUEST, "invalid_url", None),
        ] {
            let response = error.into_response();
            assert_eq!(response.status(), expected);
            let bytes = axum::body::to_bytes(response.into_body(), 512)
                .await
                .unwrap();
            let body: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
            assert_eq!(body["descriptor_error"], code);
            assert_eq!(body["source_status"].as_u64(), source);
        }
        let url = "https://127.0.0.1/nzb?apikey=private-test-value";
        let error = fetch(&Client::new(), url, 512).await.unwrap_err();
        assert_eq!(error, InvalidUrl);
        assert!(!error.to_string().contains("private-test-value"));
    }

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
