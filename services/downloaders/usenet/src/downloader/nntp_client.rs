use super::nntp_args;
use crate::config::UsenetConfig;
use crate::error::AppError;
use chrono::{DateTime, Utc};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use streamarr_downloader_common::vpn::Dialer;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader, ReadHalf, WriteHalf};
use tokio::net::TcpStream;
use tokio_rustls::client::TlsStream;
use tokio_rustls::TlsConnector;
use tracing::{debug, info, warn};

type TlsReader = BufReader<ReadHalf<TlsStream<TcpStream>>>;
type TlsWriter = WriteHalf<TlsStream<TcpStream>>;
type PlainReader = BufReader<tokio::net::tcp::OwnedReadHalf>;
type PlainWriter = tokio::net::tcp::OwnedWriteHalf;

/// Only a status at the start of the server response identifies a missing
/// article. Never classify a release by searching arbitrary error text.
fn body_error(message_id: &str, response: &str) -> AppError {
    let detail = format!("BODY failed for {}: {}", message_id, response.trim());
    match response.split_ascii_whitespace().next() {
        Some("423" | "430") => AppError::ArticleMissing(detail),
        _ => AppError::Nntp(detail),
    }
}

// --- Server penalty model (mirrors SABnzbd downloader.py:44-51) ---
// How long a server is skipped after a connection/auth failure, so other
// articles don't each pay the full connect/read timeout on a dead server.
const PENALTY_UNKNOWN: Duration = Duration::from_secs(3 * 60);
const PENALTY_502: Duration = Duration::from_secs(5 * 60);
const MAX_NETWORK_DELAY: Duration = Duration::from_secs(10 * 60);
const PENALTY_TOOMANY: Duration = Duration::from_secs(10 * 60);
// Bound simultaneous handshakes independently from sustained NNTP traffic.
const MAX_DIALS: usize = 6;
const PENALTY_PERM: Duration = Duration::from_secs(10 * 60);

/// What to do with a server pool after a failure.
enum Penalty {
    /// Article-level (423/430): the server is healthy, just fetch
    /// the article elsewhere. Never blocks the server.
    ArticleLevel,
    /// One-off request failure (single read/body error). Counts toward the
    /// bad-connection tally but does not block on its own.
    Transient,
    /// Connection-level outage. Retry the provider, with increasing delays.
    Network,
    /// Block the server pool for this long, then auto-resume.
    Block(Duration),
    /// Permanent problem (bad credentials): deactivate for this long.
    Deactivate(Duration),
}

fn clues_too_many(msg: &str) -> bool {
    let m = msg.to_lowercase();
    m.contains("too many")
        || m.contains("connection limit")
        || m.contains("maximum")
        || m.contains("concurrent")
}

fn connection_limit(err: &str) -> bool {
    if !matches!(nntp_code(err), Some(400 | 481 | 482 | 502)) {
        return false;
    }
    let lower = err.to_ascii_lowercase();
    (lower.contains("connection") || lower.contains("session")) && clues_too_many(err)
}

fn clues_login(msg: &str) -> bool {
    let m = msg.to_lowercase();
    m.contains("authentication")
        || m.contains("auth")
        || m.contains("login")
        || m.contains("password")
        || m.contains("permission")
}

/// Extract a 3-digit NNTP status code from an error message, if present.
/// Only a whitespace-delimited token that is *entirely* 3 digits counts, so
/// embedded numbers like the `:563` port in "connect to host:563" or digits
/// inside a `<...>` message-id can't be mistaken for a status code. Our error
/// strings always render the code as its own token ("…failed: 481 …",
/// `BODY failed for <id>: 430 …`).
fn nntp_code(err: &str) -> Option<u16> {
    err.split_whitespace().find_map(|tok| {
        let t = tok.trim_end_matches([',', '.', ';']);
        if t.len() == 3 && t.bytes().all(|b| b.is_ascii_digit()) {
            t.parse::<u16>().ok().filter(|&c| (100..600).contains(&c))
        } else {
            None
        }
    })
}

/// Classify an NNTP/connection error into a server penalty.
fn classify_error(err: &str) -> Penalty {
    if matches!(nntp_code(err), Some(423 | 430)) {
        return Penalty::ArticleLevel;
    }
    let code = nntp_code(err);
    let is = |c: u16| code == Some(c);

    // Permanent auth/login failure → deactivate.
    if err.contains("Authentication failed")
        || is(481)
        || is(482)
        || is(452)
        || is(381)
        || ((is(500) || is(502)) && clues_login(err))
    {
        return Penalty::Deactivate(PENALTY_PERM);
    }
    // Too many connections / account sharing.
    if (is(502) || is(400) || is(481) || is(482)) && clues_too_many(err) {
        return Penalty::Block(PENALTY_TOOMANY);
    }
    // Connect / handshake / socket failure → server unreachable. Block now so
    // every other article skips it instead of each paying the connect timeout.
    if err.contains("Failed to connect")
        || err.contains("Connection timeout")
        || err.contains("TLS handshake")
        || err.contains("Connection refused")
        || is(400)
        || is(451)
    {
        return Penalty::Network;
    }
    if is(502) || is(482) {
        return Penalty::Block(PENALTY_502);
    }
    // Read/write timeout mid-request or other one-off → transient.
    if err.contains("timeout")
        || err.contains("Read failed")
        || err.contains("Write failed")
        || err.contains("Connection closed")
    {
        return Penalty::Transient;
    }
    Penalty::Block(PENALTY_UNKNOWN)
}

enum Reader {
    Plain(PlainReader),
    Tls(TlsReader),
}

enum Writer {
    Plain(PlainWriter),
    Tls(TlsWriter),
}

pub struct NntpClient {
    reader: Reader,
    writer: Writer,
    current_group: Option<String>,
    timeout: Duration,
}

impl NntpClient {
    async fn connect(
        config: &UsenetConfig,
        timeout: Duration,
        dialer: &Dialer,
    ) -> Result<Self, AppError> {
        let addr = format!("{}:{}", config.host, config.port);
        let tcp_stream =
            tokio::time::timeout(timeout, dialer.connect(&config.host, config.port, timeout))
                .await
                .map_err(|_| AppError::Nntp(format!("Connection timeout to {}", addr)))?
                .map_err(|e| AppError::Nntp(format!("Failed to connect to {}: {}", addr, e)))?;

        let mut client = if config.tls {
            let mut root_store = rustls::RootCertStore::empty();
            root_store.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());

            let tls_config = rustls::ClientConfig::builder_with_provider(
                Arc::new(rustls::crypto::aws_lc_rs::default_provider()),
            )
                .with_safe_default_protocol_versions()
                .map_err(|e| AppError::Nntp(format!("TLS configuration error: {e}")))?
                .with_root_certificates(root_store)
                .with_no_client_auth();

            let connector = TlsConnector::from(Arc::new(tls_config));
            let server_name = config
                .host
                .clone()
                .try_into()
                .map_err(|e| AppError::Nntp(format!("Invalid server name: {}", e)))?;

            let tls_stream = tokio::time::timeout(
                timeout,
                connector.connect(server_name, tcp_stream),
            )
            .await
            .map_err(|_| AppError::Nntp(format!("TLS handshake timeout for {}", addr)))?
            .map_err(|e| AppError::Nntp(format!("TLS handshake failed: {}", e)))?;

            let (read_half, write_half) = tokio::io::split(tls_stream);
            Self {
                reader: Reader::Tls(BufReader::new(read_half)),
                writer: Writer::Tls(write_half),
                current_group: None,
                timeout,
            }
        } else {
            let (read_half, write_half) = tcp_stream.into_split();
            Self {
                reader: Reader::Plain(BufReader::new(read_half)),
                writer: Writer::Plain(write_half),
                current_group: None,
                timeout,
            }
        };

        // A silent socket during connection setup is a provider outage. Do
        // not retry it for every article as if a single body read had stalled.
        let greeting = client.read_line_timeout().await.map_err(|e| {
            AppError::Nntp(format!("Failed to connect: NNTP greeting ({e})"))
        })?;
        if !matches!(greeting.split_ascii_whitespace().next(), Some("200" | "201")) {
            return Err(AppError::Nntp(format!(
                "Failed to connect: NNTP greeting rejected: {}",
                greeting.trim()
            )));
        }
        Ok(client)
    }

    pub async fn authenticate(&mut self, username: &str, password: &str) -> Result<(), AppError> {
        self.send_command(&format!("AUTHINFO USER {}", username))
            .await?;
        let response = self.read_line_timeout().await?;

        if response.starts_with("381") {
            self.send_command(&format!("AUTHINFO PASS {}", password))
                .await?;
            let response = self.read_line_timeout().await?;
            if !response.starts_with("281") {
                return Err(AppError::Nntp(format!(
                    "Authentication failed: {}",
                    response.trim()
                )));
            }
        } else if !response.starts_with("281") {
            return Err(AppError::Nntp(format!(
                "Authentication failed: {}",
                response.trim()
            )));
        }

        debug!("NNTP authentication successful");
        Ok(())
    }

    pub async fn body(
        &mut self,
        message_id: &str,
        received: Option<&AtomicU64>,
    ) -> Result<Vec<u8>, AppError> {
        let cmd = format!("BODY <{}>", nntp_args::message_id(message_id)?);

        self.send_command(&cmd).await?;
        self.read_body(message_id, received).await
    }

    async fn read_body(
        &mut self,
        message_id: &str,
        received: Option<&AtomicU64>,
    ) -> Result<Vec<u8>, AppError> {
        let response = self.read_line_timeout().await?;

        if !response.starts_with("222") {
            return Err(body_error(message_id, &response));
        }

        self.read_multiline_body(received).await
    }

    pub async fn stat(&mut self, message_id: &str) -> Result<bool, AppError> {
        let cmd = format!("STAT <{}>", nntp_args::message_id(message_id)?);

        self.send_command(&cmd).await?;
        let response = self.read_line_timeout().await?;
        match response.split_ascii_whitespace().next() {
            Some("223") => Ok(true),
            Some("423" | "430") => Ok(false),
            _ => Err(AppError::Nntp(format!("STAT failed: {}", response.trim()))),
        }
    }

    async fn send_pipeline(&mut self, message_ids: &[&str]) -> Result<(), AppError> {
        // A bad argument must not leave an incomplete batch on a pooled connection.
        let mut commands = String::new();
        for mid in message_ids {
            commands.push_str("BODY <");
            commands.push_str(nntp_args::message_id(mid)?);
            commands.push_str(">\r\n");
        }
        self.write_commands(commands.as_bytes()).await
    }

    pub async fn group(&mut self, group: &str) -> Result<(), AppError> {
        if let Some(ref current) = self.current_group {
            if current == group {
                return Ok(());
            }
        }

        self.send_command(&format!("GROUP {}", nntp_args::group(group)?))
            .await?;
        let response = self.read_line_timeout().await?;
        if response.starts_with("211") {
            self.current_group = Some(group.to_string());
            debug!("NNTP group set to: {}", group);
            Ok(())
        } else if response.starts_with("411") {
            // The group is unavailable. An article by message-id can still work.
            Ok(())
        } else {
            Err(AppError::Nntp(format!(
                "GROUP command failed for {}: {}",
                group,
                response.trim()
            )))
        }
    }

    pub async fn keepalive(&mut self) -> Result<(), AppError> {
        self.send_command("DATE").await?;
        let response = self.read_line_timeout().await?;
        if response.starts_with("111") {
            Ok(())
        } else {
            Err(AppError::Nntp(format!(
                "Keepalive failed: {}",
                response.trim()
            )))
        }
    }

    /// Read a multi-line NNTP body response (dot-stuffed, terminated by ".\r\n").
    async fn read_multiline_body(
        &mut self,
        received: Option<&AtomicU64>,
    ) -> Result<Vec<u8>, AppError> {
        let mut body = Vec::new();
        // Reuse storage across the thousands of short lines in a yEnc article.
        let mut line = Vec::new();
        loop {
            line.clear();
            self.read_raw_line_timeout(&mut line).await?;
            if line == b".\r\n" || line == b".\n" {
                break;
            }
            // A pipelined response may take many seconds to complete. Measure
            // incoming NNTP bytes now. Only verified writes advance progress.
            if let Some(bytes) = received {
                bytes.fetch_add(line.len() as u64, Ordering::Relaxed);
            }
            if line.starts_with(b"..") {
                body.extend_from_slice(&line[1..]);
            } else {
                body.extend_from_slice(&line);
            }
        }
        Ok(body)
    }

    async fn send_command(&mut self, cmd: &str) -> Result<(), AppError> {
        nntp_args::command(cmd)?;
        debug!(
            "NNTP > {}",
            if cmd.starts_with("AUTHINFO ") {
                "AUTHINFO ***"
            } else {
                cmd
            }
        );
        self.write_commands(format!("{cmd}\r\n").as_bytes()).await
    }

    /// The caller validates every argument before passing a complete set of commands.
    async fn write_commands(&mut self, bytes: &[u8]) -> Result<(), AppError> {
        let write_result = match &mut self.writer {
            Writer::Plain(w) => {
                tokio::time::timeout(self.timeout, async {
                    w.write_all(bytes).await?;
                    w.flush().await
                }).await
            }
            Writer::Tls(w) => {
                tokio::time::timeout(self.timeout, async {
                    w.write_all(bytes).await?;
                    w.flush().await
                }).await
            }
        };

        match write_result {
            Ok(Ok(())) => Ok(()),
            Ok(Err(e)) => Err(AppError::Nntp(format!("Write failed: {}", e))),
            Err(_) => Err(AppError::Nntp("Write timeout".to_string())),
        }
    }

    async fn read_line_timeout(&mut self) -> Result<String, AppError> {
        let mut line = String::new();
        let read_result = tokio::time::timeout(self.timeout, async {
            match &mut self.reader {
                Reader::Plain(r) => r.read_line(&mut line).await,
                Reader::Tls(r) => r.read_line(&mut line).await,
            }
        })
        .await;

        match read_result {
            Ok(Ok(0)) => Err(AppError::Nntp("Connection closed".into())),
            Ok(Ok(_)) if !line.ends_with('\n') => {
                Err(AppError::Nntp("Connection closed mid-line".into()))
            }
            Ok(Ok(_)) => {
                // Unexpected body bytes here mean the connection is out of sync.
                // Discard it without treating the payload as a provider error.
                if !matches!(
                    line.as_bytes(),
                    [
                        b'1'..=b'5',
                        b'0'..=b'9',
                        b'0'..=b'9',
                        b' ' | b'\t' | b'\r' | b'\n',
                        ..
                    ]
                ) {
                    return Err(AppError::Nntp(
                        "Read failed: invalid NNTP status line".into(),
                    ));
                }
                debug!("NNTP < {}", line.trim());
                Ok(line)
            }
            Ok(Err(e)) => Err(AppError::Nntp(format!("Read failed: {}", e))),
            Err(_) => Err(AppError::Nntp("Read timeout".to_string())),
        }
    }

    async fn read_raw_line_timeout(&mut self, buf: &mut Vec<u8>) -> Result<(), AppError> {
        let read_result = tokio::time::timeout(self.timeout, async {
            match &mut self.reader {
                Reader::Plain(r) => read_until_newline(r, buf).await,
                Reader::Tls(r) => read_until_newline(r, buf).await,
            }
        })
        .await;

        match read_result {
            Ok(Ok(())) => Ok(()),
            Ok(Err(e)) => Err(e),
            Err(_) => Err(AppError::Nntp("Read timeout".to_string())),
        }
    }
}

/// Returns true if the server's retention period has expired for the given publish date.
/// A retention of 0 means unlimited (never skip).
fn server_expired(config: &UsenetConfig, publish_date: Option<DateTime<Utc>>) -> bool {
    if config.retention_days == 0 {
        return false;
    }
    let Some(date) = publish_date else {
        return false;
    };
    let age_days = (Utc::now() - date).num_days();
    if age_days < 0 {
        return false;
    }
    age_days as u64 > config.retention_days
}

async fn read_until_newline<R: AsyncBufReadExt + Unpin>(
    reader: &mut R,
    buf: &mut Vec<u8>,
) -> Result<(), AppError> {
    loop {
        let available = reader
            .fill_buf()
            .await
            .map_err(|e| AppError::Nntp(format!("Read failed: {}", e)))?;
        if available.is_empty() {
            return Err(AppError::Nntp("Connection closed".to_string()));
        }
        if let Some(pos) = available.iter().position(|&b| b == b'\n') {
            buf.extend_from_slice(&available[..=pos]);
            let consume = pos + 1;
            reader.consume(consume);
            break;
        } else {
            let len = available.len();
            buf.extend_from_slice(available);
            reader.consume(len);
        }
    }
    Ok(())
}

#[derive(Default)]
struct Backoff {
    // A provider can reject an additional login while serving other sockets.
    // Avoid new logins for the penalty window without blocking those transfers.
    dial_after: Option<Instant>,
    until: Option<Instant>,
    outages: u8,
}

impl Backoff {
    fn network_delay(&mut self) -> Duration {
        // A brief outage shouldn't consume the player's entire wait window.
        // Count consecutive retry windows, not the number of open sockets.
        let delay = Duration::from_secs(5 << self.outages.min(7));
        self.outages = self.outages.saturating_add(1);
        delay.min(MAX_NETWORK_DELAY)
    }
}

/// Single-server connection pool with health/penalty tracking.
struct SingleServerPool {
    dialer: Dialer,
    control: Option<std::sync::Arc<streamarr_downloader_common::control::DownloadControl>>,
    config: UsenetConfig,
    timeout: Duration,
    connections: tokio::sync::Mutex<Vec<NntpClient>>,
    semaphore: tokio::sync::Semaphore,
    dials: tokio::sync::Semaphore,
    returned: tokio::sync::Notify,
    in_use: AtomicUsize,
    /// `false` after a permanent (auth) failure until the penalty elapses.
    active: AtomicBool,
    backoff: std::sync::Mutex<Backoff>,
    /// Consecutive one-off connection failures (drives the optional-server
    /// auto-deactivate / required-server block thresholds).
    bad_cons: AtomicUsize,
    /// Ensures the "server blocked" warning is logged once per outage.
    block_logged: AtomicBool,
}

impl SingleServerPool {
    fn new(config: UsenetConfig, timeout: Duration, dialer: Dialer) -> Self {
        let max_conns = config.connections;
        Self {
            config,
            timeout,
            dialer,
            control: None,
            connections: tokio::sync::Mutex::new(Vec::new()),
            semaphore: tokio::sync::Semaphore::new(max_conns),
            dials: tokio::sync::Semaphore::new(MAX_DIALS),
            returned: tokio::sync::Notify::new(),
            in_use: AtomicUsize::new(0),
            active: AtomicBool::new(true),
            backoff: std::sync::Mutex::new(Backoff::default()),
            bad_cons: AtomicUsize::new(0),
            block_logged: AtomicBool::new(false),
        }
    }

    /// Is this server currently usable? Auto-resumes (and clears the bad
    /// counters) once a block window has elapsed — SABnzbd's scheduled
    /// `trigger_server` re-enable, without a separate scheduler.
    fn available(&self) -> bool {
        let mut state = self.backoff.lock().unwrap();
        if let Some(t) = state.until {
            if Instant::now() >= t {
                state.until = None;
                self.bad_cons.store(0, Ordering::Relaxed);
                self.active.store(true, Ordering::Release);
                self.block_logged.store(false, Ordering::Relaxed);
                info!(
                    "Server {} penalty elapsed — reactivating",
                    self.config.host
                );
                return true;
            }
            return false;
        }
        self.active.load(Ordering::Acquire)
    }

    /// Fixed account restrictions always override a shorter network delay.
    fn block_for(&self, fixed: Option<Duration>, deactivate: bool, err: &str) {
        let mut state = self.backoff.lock().unwrap();
        let d = match fixed {
            Some(duration) => duration,
            None if state.until.is_some() => return,
            None => state.network_delay(),
        };
        let until = Instant::now() + d;
        state.until = Some(state.until.map_or(until, |existing| existing.max(until)));
        if deactivate {
            self.active.store(false, Ordering::Release);
        }
        drop(state);
        if !self.block_logged.swap(true, Ordering::Relaxed) {
            let snippet: String = err.chars().take(120).collect();
            warn!(
                "Server {} blocked for {}s{}: {}",
                self.config.host,
                d.as_secs(),
                if deactivate { " (deactivated)" } else { "" },
                snippet
            );
        }
    }

    /// Apply the penalty for a failure. Article-level failures never block.
    fn penalize(&self, err: &str) {
        match classify_error(err) {
            Penalty::ArticleLevel => {}
            Penalty::Transient => {
                let n = self.bad_cons.fetch_add(1, Ordering::Relaxed) + 1;
                // Optional servers follow SABnzbd's ~30%-bad threshold;
                // the required primary gets a much higher bar so a few bad
                // articles don't sideline it.
                let threshold = if self.config.optional {
                    ((self.config.connections as f64) * 0.3).ceil() as usize
                } else {
                    self.config.connections.max(4) * 3
                };
                if n >= threshold.max(1) {
                    self.block_for(None, self.config.optional, err);
                }
            }
            Penalty::Network => {
                // A failed extra socket need not stall every in-flight article.
                // Explicit server replies and a pool with no active connection
                // still back off immediately. Only real successes reset the streak.
                const DIAL_FAILURES_WHILE_ACTIVE: usize = 3;
                if self.in_use.load(Ordering::Relaxed) == 0
                    || nntp_code(err).is_some()
                    || self.bad_cons.fetch_add(1, Ordering::Relaxed) + 1
                        >= DIAL_FAILURES_WHILE_ACTIVE
                {
                    self.block_for(None, false, err);
                }
            }
            Penalty::Block(d) => self.block_for(Some(d), false, err),
            Penalty::Deactivate(d) => self.block_for(Some(d), true, err),
        }
    }

    /// A request succeeded — clear the recent-failure tally.
    fn note_success(&self) {
        self.backoff.lock().unwrap().outages = 0;
        self.bad_cons.store(0, Ordering::Relaxed);
        self.block_logged.store(false, Ordering::Relaxed);
    }

    async fn connect(&self) -> Result<NntpClient, AppError> {
        let mut client = NntpClient::connect(&self.config, self.timeout, &self.dialer).await?;
        client.authenticate(&self.config.username, &self.config.password).await?;
        Ok(client)
    }

    /// Reuse an authenticated socket whenever one is returned, even while
    /// waiting for a handshake slot. A capacity rejection is specific to
    /// opening new sockets. Bad credentials and protocol errors still block.
    async fn checkout(&self) -> Result<NntpClient, AppError> {
        loop {
            if let Some(control) = &self.control {
                control.wait_if_paused().await;
            }
            if !self.available() {
                return Err(AppError::Nntp("Provider temporarily blocked".into()));
            }
            let returned = self.returned.notified();
            tokio::pin!(returned);
            returned.as_mut().enable();
            if let Some(client) = self.connections.lock().await.pop() {
                return Ok(client);
            }
            let dial = tokio::select! {
                _ = &mut returned => continue,
                slot = self.dials.acquire() => slot.expect("NNTP dial semaphore closed"),
            };
            // A handshake ahead of us may have closed admission, or a request
            // may have completed while this task was waiting for a slot.
            if !self.available() || self.control.as_ref().is_some_and(|c| c.is_paused()) {
                continue;
            }
            let delay = self.backoff.lock().unwrap().dial_after
                .and_then(|until| until.checked_duration_since(Instant::now()));
            if let Some(delay) = delay {
                drop(dial);
                if let Some(client) = self.connections.lock().await.pop() {
                    return Ok(client);
                }
                // Ongoing transfers wake waiters on release. The timeout
                // also covers a cancelled dial or a dropped, unusable socket.
                if tokio::time::timeout(delay.min(Duration::from_secs(1)), returned).await.is_ok() {
                    continue;
                }
                if self.in_use.load(Ordering::Acquire) == 0
                    && self.dials.available_permits() == MAX_DIALS
                    && self.connections.lock().await.is_empty()
                {
                    let until = self.backoff.lock().unwrap().dial_after;
                    if let Some(remaining) = until.and_then(|t| t.checked_duration_since(Instant::now())) {
                        self.block_for(Some(remaining), false, "NNTP connection limit, no usable sockets");
                        return Err(AppError::Nntp("Provider connection limit reached".into()));
                    }
                }
                continue;
            }
            if let Some(client) = self.connections.lock().await.pop() {
                return Ok(client);
            }
            match self.connect().await {
                Ok(client) => return Ok(client),
                Err(e) if connection_limit(&e.to_string()) => {
                    let mut state = self.backoff.lock().unwrap();
                    if state.dial_after.is_none_or(|t| t <= Instant::now()) {
                        state.dial_after = Some(Instant::now() + PENALTY_TOOMANY);
                        warn!("NNTP connection limit reached, reusing authenticated sockets");
                    }
                }
                Err(e) => {
                    self.penalize(&e.to_string());
                    return Err(e);
                }
            }
        }
    }

    async fn keepalive_all(&self) {
        // Reserve only idle slots, without queueing maintenance ahead of a download.
        let mut probes = tokio::task::JoinSet::new();
        let mut permits = {
            let mut idle = self.connections.lock().await;
            let count = idle.len().min(self.semaphore.available_permits());
            if count == 0 {
                return;
            }
            let Ok(permits) = self.semaphore.try_acquire_many(count as u32) else {
                return;
            };
            for mut client in idle.drain(..count) {
                probes.spawn(async move {
                    client.keepalive().await.ok()?;
                    Some(client)
                });
            }
            permits
        };

        // Let each completed probe unblock a request immediately. After a long
        // pause every socket may have expired. acquire() reconnects on demand
        // with the normal provider checks, backoff and VPN dialer.
        let mut expired = 0;
        while let Some(result) = probes.join_next().await {
            if let Ok(Some(client)) = result {
                self.connections.lock().await.push(client);
                self.returned.notify_one();
            } else {
                expired += 1;
            }
            drop(permits.split(1));
        }
        if expired > 0 {
            debug!("Dropped {expired} expired idle NNTP connections");
        }
    }

    async fn for_groups(&self, groups: &[String]) -> Result<NntpPoolGuard<'_>, AppError> {
        let mut guard = self.acquire().await?;
        if let Some(group) = groups.first() {
            if let Err(e) = guard.client_mut().group(group).await {
                // A late GROUP reply must never be consumed by the next command.
                self.penalize(&e.to_string());
                return Err(e);
            }
        }
        Ok(guard)
    }

    async fn acquire(&self) -> Result<NntpPoolGuard<'_>, AppError> {
        // Skip a blocked/deactivated server immediately — no connect attempt,
        // so callers don't each pay the connect timeout on a dead server.
        if !self.available() {
            return Err(AppError::Nntp(format!(
                "Server {} temporarily blocked",
                self.config.host
            )));
        }

        let permit = self
            .semaphore
            .acquire()
            .await
            .map_err(|e| AppError::Nntp(format!("Semaphore error: {}", e)))?;

        let client = self.checkout().await?;

        // Count only authenticated sockets checked out for a request. Idle
        // and reconnecting connections do not count as active.
        self.in_use.fetch_add(1, Ordering::Relaxed);
        Ok(NntpPoolGuard {
            in_use: &self.in_use,
            client: Some(client),
            pool_conns: &self.connections,
            returned: &self.returned,
            _permit: permit,
        })
    }
}

/// Connection pool with primary + backup server fallback.
/// When an article is not found on the primary server, backup servers
/// are tried in order — just like SABnzbd.
pub struct NntpPool {
    primary: SingleServerPool,
    primary_config: UsenetConfig,
    backups: Vec<SingleServerPool>,
    backup_configs: Vec<UsenetConfig>,
    /// Shared bound for speculative batches waiting for ordered writes.
    /// The per-server semaphore separately limits real NNTP sockets.
    read_ahead: Arc<tokio::sync::Semaphore>,
}

impl NntpPool {
    pub fn active_connections(&self) -> usize {
        std::iter::once(&self.primary)
            .chain(&self.backups)
            .map(|pool| pool.in_use.load(Ordering::Relaxed))
            .sum()
    }

    pub fn with_backups(
        config: UsenetConfig,
        backup_configs: Vec<UsenetConfig>,
        timeout: Duration,
        dialer: Dialer,
    ) -> Self {
        let backups = backup_configs
            .iter()
            .map(|c| SingleServerPool::new(c.clone(), timeout, dialer.clone()))
            .collect();
        Self {
            read_ahead: Arc::new(tokio::sync::Semaphore::new(config.connections)),
            primary: SingleServerPool::new(config.clone(), timeout, dialer),
            primary_config: config,
            backup_configs,
            backups,

        }
    }

    pub async fn disconnect(&self) {
        self.primary.connections.lock().await.clear();
        for server in &self.backups {
            server.connections.lock().await.clear();
        }
    }

    pub fn with_control(
        mut self,
        control: &std::sync::Arc<streamarr_downloader_common::control::DownloadControl>,
    ) -> Self {
        self.primary.control = Some(control.clone());
        for server in &mut self.backups {
            server.control = Some(control.clone());
        }
        self
    }

    pub(super) fn try_read_ahead(&self) -> Option<tokio::sync::OwnedSemaphorePermit> {
        self.read_ahead.clone().try_acquire_owned().ok()
    }

    /// Number of server pools (primary + backups).
    pub fn server_count(&self) -> usize {
        1 + self.backups.len()
    }

    /// Servers (primary + backups) in selection order: ascending `priority`,
    /// the primary winning ties (pushed first; `sort_by_key` is stable).
    /// Mirrors SABnzbd's server priority levels.
    fn ordered_servers(&self) -> Vec<(&SingleServerPool, &UsenetConfig)> {
        let mut v: Vec<(&SingleServerPool, &UsenetConfig)> =
            Vec::with_capacity(1 + self.backups.len());
        v.push((&self.primary, &self.primary_config));
        for (b, c) in self.backups.iter().zip(self.backup_configs.iter()) {
            v.push((b, c));
        }
        v.sort_by_key(|(_, c)| c.priority);
        v
    }

    /// Pre-check a sample of message IDs using STAT to detect dead/DMCA'd releases.
    /// Returns (missing_count, sampled_count).
    /// If >50% are missing, the release is considered unavailable.
    pub async fn pre_check(&self, message_ids: &[String], groups: &[String]) -> Result<(usize, usize), AppError> {
        const SAMPLE_SIZE: usize = 10;

        if message_ids.is_empty() {
            return Ok((0, 0));
        }

        // Pick a uniform sample: up to SAMPLE_SIZE evenly distributed across all segments
        let sample: Vec<&String> = if message_ids.len() <= SAMPLE_SIZE {
            message_ids.iter().collect()
        } else {
            let step = message_ids.len() / SAMPLE_SIZE;
            (0..SAMPLE_SIZE).map(|i| &message_ids[i * step]).collect()
        };

        let mut sampled = 0;
        let mut missing = 0usize;

        for mid in &sample {
            let mut guard = self.primary.for_groups(groups).await?;
            match guard.client_mut().stat(mid).await {
                Ok(true) => {
                    guard.release().await;
                    sampled += 1;
                }
                Ok(false) => {
                    guard.release().await;
                    sampled += 1;
                    missing += 1;
                    debug!("pre_check: STAT 430 for {}", mid);
                }
                Err(e) => {
                    // Connection error during pre-check — treat as inconclusive, not missing
                    self.primary.penalize(&e.to_string());
                    return Err(e);
                }
            }
        }

        info!("Pre-check: {}/{} sampled articles missing on primary server", missing, sampled);
        Ok((missing, sampled))
    }

    /// Fetch an article body, trying servers in priority order and skipping
    /// any that are retention-expired or currently blocked. A blocked server
    /// is skipped instantly (no connect attempt), so a dead primary no longer
    /// costs the connect timeout on every single article — the core fix vs.
    /// the old fixed primary→backup-every-time loop.
    /// `publish_date` is used to skip servers whose retention has expired.
    pub async fn fetch_article(
        &self,
        message_id: &str,
        groups: &[String],
        publish_date: Option<DateTime<Utc>>,
        received: Option<&AtomicU64>,
    ) -> Result<Vec<u8>, AppError> {
        let mut unavailable = None;
        let mut missing = None;

        for (pool, cfg) in self.ordered_servers() {
            if server_expired(cfg, publish_date) {
                debug!(
                    "Skipping {} for {} — retention {} days exceeded",
                    cfg.host, message_id, cfg.retention_days
                );
                continue;
            }
            if !pool.available() {
                debug!("Skipping {} for {} — server blocked", cfg.host, message_id);
                unavailable = Some(AppError::Nntp("Provider temporarily blocked".into()));
                continue;
            }
            match self.try_fetch_with_group(pool, message_id, groups, received).await {
                Ok(body) => return Ok(body),
                Err(e @ AppError::ArticleMissing(_)) => missing = Some(e),
                Err(e) => {
                    debug!("Article {} failed on {}: {}", message_id, cfg.host, e);
                    unavailable = Some(e);
                }
            }
        }

        // Even a confirmed miss on one provider is inconclusive while a
        // second eligible provider is unreachable.
        Err(unavailable.or(missing).unwrap_or_else(|| {
            AppError::Nntp("Article outside retention on every server".into())
        }))
    }

    pub fn available(&self) -> bool {
        self.primary.available() || self.backups.iter().any(SingleServerPool::available)
    }

    pub fn within_retention(&self, date: Option<DateTime<Utc>>) -> bool {
        self.ordered_servers().iter().any(|(_, cfg)| !server_expired(cfg, date))
    }

    /// Hand off each complete response immediately. An outage in a later
    /// BODY must not erase the earlier, independently verifiable articles.
    pub(super) async fn pipeline<'a>(
        &'a self,
        ids: Vec<&'a str>,
        groups: &[String],
        date: Option<DateTime<Utc>>,
    ) -> Result<Pipeline<'a>, AppError> {
        let (pool, _) = self
            .ordered_servers()
            .into_iter()
            .find(|(pool, cfg)| !server_expired(cfg, date) && pool.available())
            .ok_or_else(|| AppError::Nntp("No available NNTP server".into()))?;
        let mut guard = pool.for_groups(groups).await?;
        if let Err(e) = guard.client_mut().send_pipeline(&ids).await {
            pool.penalize(&e.to_string());
            return Err(e);
        }
        Ok(Pipeline {
            pool,
            guard: Some(guard),
            ids: ids.into_iter(),
        })
    }

    /// Fetch from a specific server pool, sending GROUP command first if needed.
    async fn try_fetch_with_group(
        &self,
        pool: &SingleServerPool,
        message_id: &str,
        groups: &[String],
        received: Option<&AtomicU64>,
    ) -> Result<Vec<u8>, AppError> {
        let mut guard = pool.for_groups(groups).await?;

        match guard.client_mut().body(message_id, received).await {
            Ok(body) => {
                guard.release().await;
                pool.note_success();
                Ok(body)
            }
            Err(e) => {
                // Article-missing (430 etc.) classifies as ArticleLevel and
                // does NOT block the server; connection-level errors do.
                pool.penalize(&e.to_string());
                Err(e)
            }
        }
    }

    pub async fn keepalive_all(&self) {
        self.primary.keepalive_all().await;
        for backup in &self.backups {
            backup.keepalive_all().await;
        }
    }
}

/// Only a completely drained socket can return to the pool. Dropping
/// this reader mid-batch (including cancellation) closes the connection.
pub(super) struct Pipeline<'a> {
    pool: &'a SingleServerPool,
    guard: Option<NntpPoolGuard<'a>>,
    ids: std::vec::IntoIter<&'a str>,
}

impl Pipeline<'_> {
    pub(super) async fn next(
        &mut self,
        received: Option<&AtomicU64>,
    ) -> Option<Result<Vec<u8>, AppError>> {
        let guard = self.guard.as_mut()?;
        let result = guard
            .client_mut()
            .read_body(self.ids.next()?, received)
            .await;
        match &result {
            Ok(_) => self.pool.note_success(),
            Err(AppError::ArticleMissing(_)) => {}
            Err(e) => {
                self.pool.penalize(&e.to_string());
                self.guard.take();
                return Some(result);
            }
        }
        if self.ids.len() == 0 {
            self.guard.take().unwrap().release().await;
        }
        Some(result)
    }
}

pub struct NntpPoolGuard<'a> {
    in_use: &'a AtomicUsize,
    client: Option<NntpClient>,
    pool_conns: &'a tokio::sync::Mutex<Vec<NntpClient>>,
    returned: &'a tokio::sync::Notify,
    _permit: tokio::sync::SemaphorePermit<'a>,
}

impl<'a> NntpPoolGuard<'a> {
    pub fn client_mut(&mut self) -> &mut NntpClient {
        self.client.as_mut().unwrap()
    }

    /// Return the connection to the pool explicitly (before drop).
    pub async fn release(mut self) {
        if let Some(client) = self.client.take() {
            self.pool_conns.lock().await.push(client);
            self.returned.notify_one();
        }
    }
}

impl<'a> Drop for NntpPoolGuard<'a> {
    fn drop(&mut self) {
        // Only release() returns an explicitly drained stream. Cancellation
        // can interrupt any read or write, leaving pipelined replies pending.
        self.in_use.fetch_sub(1, Ordering::Relaxed);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    async fn test_pair() -> (NntpClient, TcpStream) {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let stream = TcpStream::connect(listener.local_addr().unwrap())
            .await
            .unwrap();
        let (server, _) = listener.accept().await.unwrap();
        let (reader, writer) = stream.into_split();
        let client = NntpClient {
            reader: Reader::Plain(BufReader::new(reader)),
            writer: Writer::Plain(writer),
            current_group: None,
            timeout: Duration::from_secs(5),
        };
        (client, server)
    }

    #[tokio::test]
    async fn cancelled_pipeline_never_returns_unread_replies_to_the_pool() {
        let pool = Arc::new(SingleServerPool::new(
            cfg(false),
            Duration::from_secs(5),
            Dialer::Direct,
        ));
        let (client, mut peer) = test_pair().await;
        pool.connections.lock().await.push(client);
        let used = pool.clone();
        let task = tokio::spawn(async move {
            let mut guard = used.acquire().await.unwrap();
            guard
                .client_mut()
                .send_pipeline(&["a@test", "b@test"])
                .await
                .unwrap();
            guard.client_mut().read_body("a@test", None).await.unwrap();
            panic!("partial response unexpectedly completed");
        });
        let mut reader = BufReader::new(&mut peer);
        for id in ["a@test", "b@test"] {
            let mut line = String::new();
            reader.read_line(&mut line).await.unwrap();
            assert_eq!(line, format!("BODY <{id}>\r\n"));
        }
        peer.write_all(b"222 body\r\n=ybegin part=1\r\n")
            .await
            .unwrap();
        task.abort();
        assert!(task.await.unwrap_err().is_cancelled());
        assert_eq!(pool.in_use.load(Ordering::Relaxed), 0);
        assert_eq!(pool.semaphore.available_permits(), pool.config.connections);
        assert!(
            pool.connections.lock().await.is_empty(),
            "cancelled stream reused"
        );
    }

    #[tokio::test]
    async fn invalid_pipeline_reply_drops_only_that_connection() {
        let pool =
            NntpPool::with_backups(cfg(false), vec![], Duration::from_secs(1), Dialer::Direct);
        let (client, mut peer) = test_pair().await;
        pool.primary.connections.lock().await.push(client);
        peer.write_all(b"=ybegin part=2\r\n.\r\n").await.unwrap();
        let mut replies = pool.pipeline(vec!["first@test", "next@test"], &[], None).await.unwrap();
        let err = replies.next(None).await.unwrap().expect_err("bad framing must discard the connection");
        assert!(replies.next(None).await.is_none());
        assert!(!err.to_string().contains("=ybegin"));
        assert!(pool.available());
        assert!(pool.primary.connections.lock().await.is_empty());
    }

    #[tokio::test]
    async fn excess_login_waits_for_a_working_connection_instead_of_blocking_the_pool() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let pool = SingleServerPool::new(
            UsenetConfig {
                host: addr.ip().to_string(),
                port: addr.port(),
                tls: false,
                connections: 2,
                ..cfg(false)
            },
            Duration::from_secs(1),
            Dialer::Direct,
        );
        let (client, _peer) = test_pair().await;
        pool.connections.lock().await.push(client);
        let busy = pool.acquire().await.unwrap();
        let excess = pool.acquire();
        tokio::pin!(excess);
        let reject = async {
            let (mut socket, _) = listener.accept().await.unwrap();
            socket.write_all(b"200 ready\r\n").await.unwrap();
            let mut reader = BufReader::new(&mut socket);
            let mut line = String::new();
            reader.read_line(&mut line).await.unwrap();
            assert!(line.starts_with("AUTHINFO USER "));
            socket.write_all(b"502 too many connections\r\n").await.unwrap();
            while pool.backoff.lock().unwrap().dial_after.is_none() {
                tokio::task::yield_now().await;
            }
        };
        tokio::select! {
            _ = &mut excess => panic!("a full provider failed a healthy transfer"),
            _ = reject => {},
            _ = tokio::time::sleep(Duration::from_secs(2)) => panic!("login limit not recorded"),
        }
        assert!(pool.available());
        busy.release().await;
        let reused = tokio::time::timeout(Duration::from_secs(1), excess)
            .await.unwrap().unwrap();
        assert_eq!(pool.in_use.load(Ordering::Relaxed), 1);
        assert!(pool.backoff.lock().unwrap().dial_after.is_some());
        // If the last authenticated connection dies, release the job slot
        // rather than waiting forever, and do not keep trying new logins.
        drop(reused);
        let outcome = tokio::time::timeout(Duration::from_secs(2), pool.acquire())
            .await.unwrap();
        assert!(outcome.is_err());
        assert!(!pool.available());
        assert!(tokio::time::timeout(Duration::from_millis(50), listener.accept()).await.is_err());
    }

    #[test]
    fn only_a_clear_connection_limit_is_a_recoverable_login_rejection() {
        assert!(connection_limit("Authentication failed: 502 Too many connections"));
        assert!(connection_limit("NNTP greeting rejected: 400 Connection limit exceeded"));
        assert!(!connection_limit("Authentication failed: 481 too many failed logins"));
        assert!(!connection_limit("Authentication failed: 502 incorrect password"));
        assert!(!connection_limit("Failed to connect: timeout"));
    }

    #[tokio::test]
    async fn one_failed_dial_does_not_interrupt_other_transfers() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let config = UsenetConfig {
            host: addr.ip().to_string(),
            port: addr.port(),
            tls: false,
            connections: 2,
            ..cfg(false)
        };
        let pool = SingleServerPool::new(config, Duration::from_secs(1), Dialer::Direct);
        let (client, _peer) = test_pair().await;
        pool.connections.lock().await.push(client);
        let active = pool.acquire().await.unwrap();
        let rejection = tokio::spawn(async move {
            drop(listener.accept().await.unwrap());
        });
        assert!(pool.acquire().await.is_err());
        rejection.await.unwrap();
        assert!(pool.available(), "one dial stopped a working provider");
        pool.note_success();
        for _ in 0..3 {
            pool.penalize("Failed to connect: WireGuard unavailable");
        }
        assert!(!pool.available(), "repeated outage should back off");
        drop(active);
    }

    #[tokio::test]
    async fn pipeline_distinguishes_a_missing_article_from_a_provider_rejection() {
        let pool =
            NntpPool::with_backups(cfg(false), vec![], Duration::from_secs(2), Dialer::Direct);
        let (client, mut peer) = test_pair().await;
        pool.primary.connections.lock().await.push(client);
        // Missing GROUP and BODY can both be consumed safely. A connection
        // limit rejects the batch even if the remaining replies never arrive.
        peer.write_all(b"411 unavailable\r\n430 missing\r\n222 body\r\nnext\r\n.\r\n")
            .await
            .unwrap();
        let ids = vec!["first@test", "next@test"];
        let mut results = pool.pipeline(ids.clone(), &["example".into()], None).await.unwrap();
        assert!(matches!(results.next(None).await, Some(Err(AppError::ArticleMissing(_)))));
        assert_eq!(results.next(None).await.unwrap().unwrap(), b"next\r\n");
        assert!(results.next(None).await.is_none());
        assert!(pool.available());
        assert_eq!(pool.primary.connections.lock().await.len(), 1);
        peer.write_all(b"400 too many connections\r\n")
            .await
            .unwrap();
        let mut results = pool.pipeline(ids, &[], None).await.unwrap();
        let err = results.next(None).await.unwrap().unwrap_err();
        assert!(results.next(None).await.is_none());
        assert!(err.to_string().contains("400"));
        assert!(!pool.available());
        assert!(pool.primary.connections.lock().await.is_empty());
    }

    #[tokio::test]
    async fn group_failure_cannot_feed_a_late_reply_to_body() {
        let pool =
            NntpPool::with_backups(cfg(false), vec![], Duration::from_secs(1), Dialer::Direct);
        let (client, mut peer) = test_pair().await;
        pool.primary.connections.lock().await.push(client);
        peer.write_all(b"400 unavailable\r\n222 stale\r\nold data\r\n.\r\n")
            .await
            .unwrap();
        let err = pool
            .fetch_article("test@id", &["example".into()], None, None)
            .await
            .unwrap_err();
        assert!(err.to_string().contains("400"));
        assert!(!pool.available());
        assert!(pool.primary.connections.lock().await.is_empty());
    }

    async fn idle_test_connection() -> NntpClient {
        let (client, mut server) = test_pair().await;
        tokio::spawn(async move {
            use tokio::io::AsyncReadExt;
            let mut request = [0u8; 64];
            let _ = server.read(&mut request).await;
            let _ = server.write_all(b"111 20261114120000\r\n").await;
        });
        client
    }

    #[tokio::test]
    async fn keepalive_does_not_redial_stale_sockets_after_a_pause() {
        let provider = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = provider.local_addr().unwrap();
        let config = UsenetConfig {
            host: addr.ip().to_string(),
            port: addr.port(),
            tls: false,
            connections: 4,
            ..cfg(false)
        };
        let pool = SingleServerPool::new(config, Duration::from_secs(5), Dialer::Direct);
        for _ in 0..4 {
            let (client, server) = test_pair().await;
            drop(server);
            pool.connections.lock().await.push(client);
        }
        tokio::select! {
            _ = provider.accept() => panic!("idle maintenance opened an unsolicited connection"),
            _ = pool.keepalive_all() => {}
            _ = tokio::time::sleep(Duration::from_secs(2)) => panic!("pool stayed blocked"),
        }
        assert!(pool.connections.lock().await.is_empty());
        assert_eq!(pool.semaphore.available_permits(), 4);
        assert!(pool.available());
    }

    #[tokio::test]
    async fn keepalive_releases_healthy_sockets_before_the_slowest_probe() {
        use tokio::io::AsyncReadExt;
        let config = UsenetConfig {
            connections: 2,
            ..cfg(false)
        };
        let pool = Arc::new(SingleServerPool::new(
            config,
            Duration::from_secs(5),
            Dialer::Direct,
        ));
        let (slow, mut peer) = test_pair().await;
        let fast = idle_test_connection().await;
        pool.connections.lock().await.extend([slow, fast]);
        let checking = pool.clone();
        let task = tokio::spawn(async move { checking.keepalive_all().await });
        let mut command = [0; 6];
        peer.read_exact(&mut command).await.unwrap();
        assert_eq!(&command, b"DATE\r\n");
        let guard = tokio::time::timeout(Duration::from_secs(2), pool.acquire())
            .await
            .expect("healthy connection held behind another probe")
            .unwrap();
        assert_eq!(pool.semaphore.available_permits(), 0);
        peer.write_all(b"111 20261114120000\r\n").await.unwrap();
        task.await.unwrap();
        assert_eq!(pool.semaphore.available_permits(), 1);
        guard.release().await;
        assert_eq!(pool.connections.lock().await.len(), 2);
        assert_eq!(pool.semaphore.available_permits(), 2);
    }

    #[tokio::test]
    async fn keepalive_does_not_replace_checked_out_connections() {
        let mut config = cfg(false);
        config.connections = 3;
        let pool = SingleServerPool::new(config, Duration::from_secs(1), Dialer::Direct);
        let _active = pool.semaphore.acquire_many(2).await.unwrap();
        pool.connections.lock().await.push(idle_test_connection().await);
        tokio::time::timeout(Duration::from_secs(2), pool.keepalive_all())
            .await.expect("keepalive stalled");
        assert_eq!(pool.connections.lock().await.len(), 1);
        assert_eq!(pool.semaphore.available_permits(), 1);
    }

    #[tokio::test]
    async fn keepalive_handles_previously_inflated_pool_without_deadlock() {
        let mut config = cfg(false);
        config.connections = 1;
        let pool = SingleServerPool::new(config, Duration::from_secs(1), Dialer::Direct);
        for _ in 0..2 {
            pool.connections.lock().await.push(idle_test_connection().await);
        }
        tokio::time::timeout(Duration::from_secs(2), pool.keepalive_all())
            .await.expect("keepalive requested more permits than pool capacity");
        assert_eq!(pool.semaphore.available_permits(), 1);
    }

    fn cfg(optional: bool) -> UsenetConfig {
        UsenetConfig {
            host: "news.example.com".into(),
            port: 563,
            tls: true,
            username: "u".into(),
            password: uuid::Uuid::new_v4().to_string(),
            connections: 10,
            retention_days: 0,
            priority: 0,
            optional,
        }
    }

    #[test]
    fn only_a_definitive_article_status_means_missing() {
        for reply in ["430 no such article", "423 no article"] {
            assert!(matches!(body_error("<x@y>", reply), AppError::ArticleMissing(_)));
        }
        for reply in ["451 unavailable", "400 retry in 430 seconds", "upstream: 423 missing", ""] {
            assert!(matches!(body_error("<430@x>", reply), AppError::Nntp(_)));
        }
    }

    #[tokio::test]
    async fn rejected_greeting_blocks_the_pool_before_login() {
        use tokio::io::AsyncReadExt;
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let config = UsenetConfig {
            host: address.ip().to_string(),
            port: address.port(),
            tls: false,
            ..cfg(false)
        };
        let pool = SingleServerPool::new(config, Duration::from_secs(2), Dialer::Direct);
        let rejected = tokio::spawn(async move {
            let (mut socket, _) = listener.accept().await.unwrap();
            socket.write_all(b"400 temporarily unavailable\r\n").await.unwrap();
            socket.read(&mut [0u8; 1]).await.unwrap()
        });
        assert!(pool.acquire().await.is_err());
        assert_eq!(rejected.await.unwrap(), 0, "client sent login after rejection");
        assert!(!pool.available());
    }

    #[tokio::test]
    async fn blocked_providers_are_inconclusive_even_for_a_numeric_id() {
        let pool = NntpPool::with_backups(
            cfg(false),
            Vec::new(),
            Duration::from_secs(1),
            Dialer::Direct,
        );
        pool.primary
            .block_for(Some(Duration::from_secs(60)), false, "timeout");
        assert!(!pool.available());
        let err = pool.fetch_article("430", &[], None, None).await.unwrap_err();
        assert!(matches!(err, AppError::Nntp(_)));
    }

    #[test]
    fn nntp_code_ignores_message_ids() {
        assert_eq!(nntp_code("Authentication failed: 481 No permission"), Some(481));
        assert_eq!(nntp_code("BODY failed for <abc123@host>: 430 no such article"), Some(430));
        // Digits inside a message-id must not be picked up as a status code.
        assert_eq!(nntp_code("BODY failed for <451999@x>: 222 ok"), Some(222));
        assert_eq!(nntp_code("Failed to connect to host:563: refused"), None);
    }

    #[test]
    fn classify_distinguishes_article_from_server_errors() {
        assert!(matches!(
            classify_error("BODY failed for <x@y>: 430 no such article"),
            Penalty::ArticleLevel
        ));
        assert!(matches!(
            classify_error("Authentication failed: 481 bad user"),
            Penalty::Deactivate(_)
        ));
        assert!(matches!(
            classify_error("Failed to connect to news.x:563: connection refused"),
            Penalty::Network
        ));
        assert!(matches!(
            classify_error("BODY failed for <x@y>: 502 too many connections"),
            Penalty::Block(d) if d == PENALTY_TOOMANY
        ));
        assert!(matches!(
            classify_error("Read timeout"),
            Penalty::Transient
        ));
    }

    #[test]
    fn block_makes_server_unavailable_then_auto_resumes() {
        let pool = SingleServerPool::new(cfg(false), Duration::from_secs(1), Dialer::Direct);
        assert!(pool.available());

        // A short block makes it unavailable...
        pool.block_for(Some(Duration::from_millis(60)), false, "boom");
        assert!(!pool.available());

        // ...and it auto-resumes once the window elapses, clearing bad_cons.
        pool.bad_cons.store(5, Ordering::Relaxed);
        std::thread::sleep(Duration::from_millis(80));
        assert!(pool.available());
        assert_eq!(pool.bad_cons.load(Ordering::Relaxed), 0);
    }

    #[test]
    fn repeated_network_failures_back_off_per_window_until_a_success() {
        let pool = SingleServerPool::new(cfg(false), Duration::from_secs(1), Dialer::Direct);
        for _ in 0..10 {
            pool.penalize("Connection timeout");
        }
        let mut state = pool.backoff.lock().unwrap();
        assert_eq!(state.outages, 1);
        assert_eq!(state.network_delay(), Duration::from_secs(10));
        for _ in 0..300 {
            assert!(state.network_delay() <= MAX_NETWORK_DELAY);
        }
        assert_eq!(state.network_delay(), MAX_NETWORK_DELAY);
        state.until = None;
        drop(state);
        pool.note_success();
        assert_eq!(pool.backoff.lock().unwrap().network_delay(), Duration::from_secs(5));
        pool.penalize("400 too many connections");
        assert!(pool.backoff.lock().unwrap().until.unwrap() > Instant::now() + Duration::from_secs(500));
    }

    #[test]
    fn missing_articles_never_block_the_server() {
        let pool = SingleServerPool::new(cfg(true), Duration::from_secs(1), Dialer::Direct);
        for _ in 0..100 {
            pool.penalize("BODY failed for <x@y>: 430 no such article");
        }
        assert!(pool.available(), "article-missing must not block the server");
    }

    #[test]
    fn optional_server_deactivates_after_enough_transient_failures() {
        let pool = SingleServerPool::new(cfg(true), Duration::from_secs(1), Dialer::Direct);
        // threshold = ceil(connections * 0.3) = ceil(10 * 0.3) = 3
        pool.penalize("Read timeout");
        pool.penalize("Read timeout");
        assert!(pool.available());
        pool.penalize("Read timeout");
        assert!(!pool.available(), "optional server should block at 30% bad");
    }
}
