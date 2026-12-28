//! The extractor has no sockets. Validate each metadata request and stream the
//! payload separately through a single read lease on the downloader network.
use std::{collections::BTreeMap, process::Stdio, time::Duration};

use base64::{engine::general_purpose::STANDARD, Engine};
use reqwest::{header, Method, RequestBuilder, Response, Url};
use ring::digest::{digest, SHA256};
use serde::{Deserialize, Serialize};
use streamarr_downloader_common::vpn::Lease;
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    time::timeout,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Audio,
    Trailer,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Self::Audio => "audio",
            Self::Trailer => "trailer",
        }
    }

    pub fn file(self) -> &'static str {
        match self {
            Self::Audio => "recording.m4a",
            Self::Trailer => "trailer.mp4",
        }
    }

    pub fn max_bytes(self) -> u64 {
        match self {
            Self::Audio => 96 * 1024 * 1024,
            Self::Trailer => 512 * 1024 * 1024,
        }
    }
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Source {
    pub source_id: String,
    pub kind: Kind,
}

impl Source {
    pub fn valid(&self) -> bool {
        self.source_id.len() == 11
            && self
                .source_id
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
    }
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Metadata {
    pub source_id: String,
    pub kind: Kind,
    title: String,
    track: String,
    album: String,
    artist: String,
    channel: String,
    channel_id: String,
    duration_ms: u64,
    audio_kbps: u32,
}

impl Metadata {
    pub fn fingerprint(&self) -> String {
        let bytes = serde_json::to_vec(self).expect("fixed metadata schema");
        digest(&SHA256, &bytes)
            .as_ref()
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect()
    }
}

// Short-lived, signed CDN URLs stay in memory and out of Debug, errors and logs.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Candidate {
    pub metadata: Metadata,
    url: String,
    bytes: Option<u64>,
    agent: String,
}

#[derive(Debug)]
pub enum Failure {
    Unsupported,
    Changed,
    Retry(Duration),
    Storage,
    Cancelled,
}

impl Failure {
    pub fn message(&self) -> &'static str {
        match self {
            Self::Unsupported => "Source unavailable or unsupported",
            Self::Changed => "Source changed after selection",
            Self::Retry(_) => "Provider or network temporarily unavailable",
            Self::Storage => "Download storage unavailable",
            Self::Cancelled => "Cancelled",
        }
    }
}

type Result<T> = std::result::Result<T, Failure>;
pub const RETRY: Failure = Failure::Retry(Duration::from_secs(8));

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Query {
    method: String,
    url: String,
    headers: BTreeMap<String, String>,
    body: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum FromChild {
    Request(Query),
    Result(Candidate),
    Hits(Vec<Song>),
}

#[derive(Clone, Copy)]
enum Mode<'a> {
    Video(&'a Source),
    Search(&'a str),
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Song {
    source_id: String,
    title: String,
    artist: String,
    album: String,
    duration_ms: u64,
}

impl Song {
    fn valid(&self) -> bool {
        Source {
            source_id: self.source_id.clone(),
            kind: Kind::Audio,
        }
        .valid()
            && !self.title.is_empty()
            && !self.artist.is_empty()
            && [&self.artist, &self.title, &self.album]
                .iter()
                .all(|v| v.chars().count() <= 256 && !v.chars().any(char::is_control))
            && (1000..=1_200_000).contains(&self.duration_ms)
    }
}

fn target(raw: &str) -> Result<Url> {
    let url = Url::parse(raw).map_err(|_| Failure::Unsupported)?;
    if raw.len() > 16384
        || url.scheme() != "https"
        || url.host_str().is_none()
        || url.port().is_some()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.fragment().is_some()
    {
        return Err(Failure::Unsupported);
    }
    Ok(url)
}

fn payload_url(raw: &str) -> Result<Url> {
    let url = target(raw)?;
    if !url
        .host_str()
        .is_some_and(|host| host.ends_with(".googlevideo.com"))
        || url.path() != "/videoplayback"
    {
        return Err(Failure::Unsupported);
    }
    Ok(url)
}

impl Query {
    fn check(&self, mode: Mode<'_>) -> Result<(Method, Url, Vec<u8>)> {
        let url = target(&self.url)?;
        let host = url.host_str().ok_or(Failure::Unsupported)?;
        if !matches!(
            host,
            "www.youtube.com" | "music.youtube.com" | "youtubei.googleapis.com"
        ) {
            return Err(Failure::Unsupported);
        }
        let body = STANDARD
            .decode(&self.body)
            .map_err(|_| Failure::Unsupported)?;
        let source = match mode {
            Mode::Video(source) => source,
            Mode::Search(query) => {
                if host != "music.youtube.com" {
                    return Err(Failure::Unsupported);
                }
                if self.method == "GET" && body.is_empty() && url.path() == "/" {
                    return Ok((Method::GET, url, body));
                }
                if self.method == "POST" && url.path() == "/youtubei/v1/search" {
                    let v: serde_json::Value =
                        serde_json::from_slice(&body).map_err(|_| Failure::Unsupported)?;
                    if v["query"].as_str() == Some(query) && v.get("continuation").is_none() {
                        return Ok((Method::POST, url, body));
                    }
                }
                return Err(Failure::Unsupported);
            }
        };
        let method = match self.method.as_str() {
            "GET" if body.is_empty() => {
                match url.path() {
                    "/watch" => {
                        let ids: Vec<_> = url
                            .query_pairs()
                            .filter(|(k, _)| k == "v")
                            .map(|(_, v)| v)
                            .collect();
                        if ids.len() != 1 || ids[0] != source.source_id {
                            return Err(Failure::Unsupported);
                        }
                    }
                    "/iframe_api" | "/tv" => {}
                    path if path.starts_with("/s/player/") && path.ends_with(".js") => {}
                    path if path.strip_prefix("/embed/") == Some(source.source_id.as_str()) => {}
                    _ => return Err(Failure::Unsupported),
                }
                Method::GET
            }
            "POST" if matches!(url.path(), "/youtubei/v1/player" | "/youtubei/v1/next") => {
                let v: serde_json::Value =
                    serde_json::from_slice(&body).map_err(|_| Failure::Unsupported)?;
                if v["videoId"].as_str() != Some(&source.source_id) {
                    return Err(Failure::Unsupported);
                }
                Method::POST
            }
            _ => return Err(Failure::Unsupported),
        };
        Ok((method, url, body))
    }

    async fn request(self, lease: &Lease<()>, mode: Mode<'_>) -> Result<Vec<u8>> {
        let (method, url, body) = self.check(mode)?;
        let mut builder = lease.public_request(method, url).map_err(|_| RETRY)?;
        for (k, v) in self.headers {
            if matches!(
                k.as_str(),
                "user-agent"
                    | "content-type"
                    | "accept"
                    | "accept-language"
                    | "x-youtube-client-name"
                    | "x-youtube-client-version"
                    | "x-goog-visitor-id"
            ) && v.len() <= 2048
            {
                builder = builder.header(k, v);
            }
        }
        let mut response = send(builder.header("accept-encoding", "identity").body(body)).await?;
        let status = response.status().as_u16();
        let mime = response
            .headers()
            .get(header::CONTENT_TYPE)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("application/octet-stream")
            .to_owned();
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| RETRY)? {
            if bytes.len() + chunk.len() > 12 * 1024 * 1024 {
                return Err(Failure::Unsupported);
            }
            bytes.extend_from_slice(&chunk);
        }
        serde_json::to_vec(
            &serde_json::json!({"body":STANDARD.encode(bytes),"status":status,
            "headers":{"content-type":mime}}),
        )
        .map_err(|_| Failure::Unsupported)
    }
}

async fn send(request: RequestBuilder) -> Result<Response> {
    #[cfg(not(test))]
    let response = request.send().await.map_err(|_| RETRY)?;
    // Unit tests have no live HTTP fallback, including requests by the Python helper.
    #[cfg(test)]
    let response = crate::tests::offline::response(request.build().unwrap());
    let status = response.status();
    if status.as_u16() == 429 || status.is_server_error() {
        return Err(Failure::Retry(retry_delay(
            response.headers().get(header::RETRY_AFTER),
        )));
    }
    Ok(response)
}

fn retry_delay(value: Option<&header::HeaderValue>) -> Duration {
    let delay = value
        .and_then(|v| v.to_str().ok())
        .and_then(|s| {
            s.parse::<u64>().ok().or_else(|| {
                chrono::DateTime::parse_from_rfc2822(s)
                    .ok()
                    .map(|dt| (dt.timestamp() - chrono::Utc::now().timestamp()).max(0) as u64)
            })
        })
        .unwrap_or(30);
    Duration::from_secs(delay.max(10))
}

impl Candidate {
    fn verify(&self, source: &Source) -> Result<()> {
        let m = &self.metadata;
        if m.source_id != source.source_id
            || m.kind != source.kind
            || m.channel_id.is_empty()
            || m.title.is_empty()
            || m.duration_ms < 1000
            || m.duration_ms
                > if m.kind == Kind::Trailer {
                    600_000
                } else {
                    1_200_000
                }
            || self.bytes.is_some_and(|n| n == 0 || n > m.kind.max_bytes())
        {
            return Err(Failure::Unsupported);
        }
        payload_url(&self.url)?;
        Ok(())
    }

    pub async fn stream(&self, lease: &Lease<()>) -> Result<(Response, u64)> {
        let mut url = payload_url(&self.url)?;
        for _ in 0..=3 {
            let req = lease
                .public_request(Method::GET, url.clone())
                .map_err(|_| RETRY)?
                .timeout(Duration::from_secs(3600))
                .header(header::USER_AGENT, &self.agent)
                .header("accept-encoding", "identity");
            let res = send(req).await?;
            if res.status().is_redirection() {
                let raw = res
                    .headers()
                    .get(header::LOCATION)
                    .and_then(|h| h.to_str().ok())
                    .ok_or(Failure::Unsupported)?;
                url = payload_url(url.join(raw).map_err(|_| Failure::Unsupported)?.as_str())?;
                continue;
            }
            let size = res.content_length().ok_or(Failure::Unsupported)?;
            if res.status() != reqwest::StatusCode::OK
                || size == 0
                || size > self.metadata.kind.max_bytes()
                || self.bytes.is_some_and(|n| n != size)
            {
                return Err(Failure::Unsupported);
            }
            return Ok((res, size));
        }
        Err(Failure::Unsupported)
    }
}

// Killing only the Python parent could strand a runtime subprocess after
// cancellation. Each invocation has a fresh process group, unique to this job.
struct ProcessGroup(i32);
impl Drop for ProcessGroup {
    fn drop(&mut self) {
        if self.0 > 0 {
            // SAFETY: this is our unreaped child and its isolated process group.
            unsafe {
                libc::kill(-self.0, libc::SIGKILL);
            }
        }
    }
}

pub async fn inspect(source: &Source, lease: &Lease<()>) -> Result<Candidate> {
    if !source.valid() {
        return Err(Failure::Unsupported);
    }
    match timeout(Duration::from_secs(50), run(Mode::Video(source), lease))
        .await
        .map_err(|_| RETRY)??
    {
        FromChild::Result(candidate) => Ok(candidate),
        _ => Err(Failure::Unsupported),
    }
}

pub async fn search(query: &str, lease: &Lease<()>) -> Result<Vec<Song>> {
    match timeout(Duration::from_secs(18), run(Mode::Search(query), lease))
        .await
        .map_err(|_| RETRY)??
    {
        FromChild::Hits(hits) => Ok(hits),
        _ => Err(Failure::Unsupported),
    }
}

async fn run(mode: Mode<'_>, lease: &Lease<()>) -> Result<FromChild> {
    if !lease.ready() {
        return Err(RETRY);
    }
    #[cfg(not(test))]
    let mut command = {
        let mut command = tokio::process::Command::new("/usr/local/bin/python3");
        command.args(["-I", "-B", "/opt/streamarr/extract.py"]);
        command
    };
    #[cfg(test)]
    let mut command = crate::tests::offline::extractor();
    match mode {
        Mode::Video(source) => {
            command.args([&source.source_id, source.kind.name()]);
        }
        Mode::Search(_) => {
            command.arg("search");
        }
    }
    let mut child = command
        .env_clear()
        .env("PATH", "/usr/local/bin:/usr/bin:/bin")
        .env("HOME", "/nonexistent")
        .env("YTDLP_NO_PLUGINS", "1")
        .current_dir("/tmp")
        .kill_on_drop(true)
        .process_group(0)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| Failure::Storage)?;
    let mut group = ProcessGroup(child.id().ok_or(Failure::Storage)? as i32);
    let mut stdin = child.stdin.take().ok_or(Failure::Storage)?;
    if let Mode::Search(query) = mode {
        let mut line = serde_json::to_vec(query).map_err(|_| Failure::Unsupported)?;
        line.push(b'\n');
        stdin.write_all(&line).await.map_err(|_| Failure::Storage)?;
    }
    let mut reader = BufReader::new(child.stdout.take().ok_or(Failure::Storage)?);
    let mut budget = 48 * 1024 * 1024;
    for _ in 0..24 {
        let mut line = Vec::new();
        (&mut reader)
            .take(192 * 1024)
            .read_until(b'\n', &mut line)
            .await
            .map_err(|_| Failure::Unsupported)?;
        if !line.ends_with(b"\n") {
            return Err(Failure::Unsupported);
        }
        match serde_json::from_slice::<FromChild>(&line).map_err(|_| Failure::Unsupported)? {
            answer @ (FromChild::Result(_) | FromChild::Hits(_)) => {
                match (mode, &answer) {
                    (Mode::Video(source), FromChild::Result(candidate)) => {
                        candidate.verify(source)?
                    }
                    (Mode::Search(_), FromChild::Hits(hits))
                        if hits.len() <= 12 && hits.iter().all(Song::valid) => {}
                    _ => return Err(Failure::Unsupported),
                }
                drop(stdin);
                let result = child.wait().await.map_err(|_| Failure::Storage)?;
                group.0 = 0;
                if !result.success() {
                    return Err(Failure::Unsupported);
                }
                return Ok(answer);
            }
            FromChild::Request(q) => {
                let mut reply = q.request(lease, mode).await?;
                if reply.len() > budget {
                    return Err(Failure::Unsupported);
                }
                budget -= reply.len();
                reply.push(b'\n');
                stdin
                    .write_all(&reply)
                    .await
                    .map_err(|_| Failure::Unsupported)?;
            }
        }
    }
    Err(Failure::Unsupported)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_the_requested_id_and_the_expected_path_are_allowed() {
        let src = Source {
            source_id: "USERFIX1234".to_owned(),
            kind: Kind::Audio,
        };
        let mut req = Query {
            method: "GET".into(),
            url: "https://www.youtube.com/watch?v=USERFIX1234".into(),
            headers: BTreeMap::new(),
            body: String::new(),
        };
        assert!(req.check(Mode::Video(&src)).is_ok());
        for url in [
            "http://www.youtube.com/watch?v=USERFIX1234",
            "https://www.youtube.com/watch?v=USERFIX1234&v=OTHERTEST01",
            "https://www.youtube.com/watch?v=OTHERTEST01",
            "https://www.youtube.com:8443/watch?v=USERFIX1234",
            "https://www.youtube.com@localhost/watch?v=USERFIX1234",
            "https://127.0.0.1/watch?v=USERFIX1234",
            "https://not-youtube.example/watch?v=USERFIX1234",
            "https://www.youtube.com/login",
        ] {
            req.url = url.into();
            assert!(req.check(Mode::Video(&src)).is_err());
        }
        req.url = "https://www.youtube.com/youtubei/v1/player".into();
        req.method = "POST".into();
        req.body = STANDARD.encode(r#"{"videoId":"USERFIX1234"}"#);
        assert!(req.check(Mode::Video(&src)).is_ok());
        req.body = STANDARD.encode(r#"{"videoId":"OTHERTEST01"}"#);
        assert!(req.check(Mode::Video(&src)).is_err());
        req.url = "https://music.youtube.com/youtubei/v1/search".into();
        req.body = STANDARD.encode(r#"{"query":"Lab"}"#);
        assert!(req.check(Mode::Search("Lab")).is_ok());
        assert!(req.check(Mode::Search("Other")).is_err());
        assert!(req.check(Mode::Video(&src)).is_err());
        assert!(payload_url("https://media.googlevideo.com/videoplayback").is_ok());
        for url in [
            "https://googlevideo.com.test/videoplayback",
            "https://www.youtube.com/videoplayback",
            "https://example.googlevideo.com/other",
            "https://192.168.1.1/videoplayback",
            "file:///tmp/fixture",
        ] {
            assert!(payload_url(url).is_err());
        }
    }

    #[test]
    fn selection_depends_on_identity_not_on_an_expiring_transport_url() {
        let mut meta = Metadata {
            source_id: "USERFIX1234".into(),
            kind: Kind::Trailer,
            title: "Sample".into(),
            track: "".into(),
            artist: "".into(),
            album: "".into(),
            channel: "Demo".into(),
            channel_id: "Fixture".into(),
            duration_ms: 12000,
            audio_kbps: 128,
        };
        let digest = meta.fingerprint();
        meta.duration_ms = 26000;
        assert_ne!(digest, meta.fingerprint());
        assert_eq!(
            retry_delay(Some(&header::HeaderValue::from_static("220"))).as_secs(),
            220
        );
        assert_eq!(retry_delay(None).as_secs(), 30);
    }
}
