use super::*;

/// Install the remote SDP and return the WebRTC answer via the signaling channel.
pub(super) fn answer_offer(
    webrtc: &gst::Element,
    sdp: &str,
    outbound: &tokio::sync::mpsc::UnboundedSender<String>,
) {
    let parsed = match gstreamer_sdp::SDPMessage::parse_buffer(sdp.as_bytes()) {
        Ok(parsed) => parsed,
        Err(error) => {
            // Reported rather than ignored: an unparsable offer and a missing answer
            // look identical from the outside — a black window and no error.
            log::error!("Das Angebot des Servers ist kein lesbares SDP: {error}");
            return;
        }
    };
    let offer = gst_webrtc::WebRTCSessionDescription::new(gst_webrtc::WebRTCSDPType::Offer, parsed);

    let remote = gst::Promise::new();
    webrtc.emit_by_name::<()>("set-remote-description", &[&offer, &remote]);
    remote.interrupt();
    log::info!("Spielstream: Angebot gesetzt, Antwort wird erzeugt");

    // The candidates the server proposes, logged before anything is sent. When ICE
    // fails this is the only thing that says *why*: an unreachable address and a
    // blocked port look identical from here otherwise, and they need different
    // answers — a firewall rule versus a misconfigured candidate.
    let candidates = offer_candidates(sdp);
    log::info!("Spielstream: {} Kandidaten im Angebot", candidates.len());
    for candidate in &candidates {
        log::info!("  {candidate}");
    }

    let element = webrtc.clone();
    let outbound = outbound.clone();
    let promise = gst::Promise::with_change_func(move |reply| {
        let Ok(Some(reply)) = reply else {
            log::error!("create-answer lieferte kein Ergebnis");
            return;
        };
        let Ok(answer) = reply.get::<gst_webrtc::WebRTCSessionDescription>("answer") else {
            log::error!("keine Antwort im Ergebnis von create-answer");
            return;
        };
        let local = gst::Promise::new();
        element.emit_by_name::<()>("set-local-description", &[&answer, &local]);
        local.interrupt();

        match answer.sdp().as_text() {
            Ok(text) => {
                let sent = outbound
                    .send(ClientMessage::Answer { sdp: text }.to_json())
                    .is_ok();
                log::info!("Spielstream: Antwort gesendet ({sent})");
            }
            Err(error) => log::error!("Die Antwort ließ sich nicht als SDP schreiben: {error}"),
        }
    });
    // Two arguments: the signal is `create-answer(options, promise)`. One argument
    // aborts inside GLib rather than returning an error.
    webrtc.emit_by_name::<()>("create-answer", &[&None::<gst::Structure>, &promise]);
}

/// ICE candidates embedded in the SDP, before trickle ICE.
pub(crate) fn offer_candidates(sdp: &str) -> Vec<String> {
    sdp.lines()
        .map(str::trim)
        .filter(|line| line.starts_with("a=candidate:"))
        .map(str::to_string)
        .collect()
}

pub(super) fn default_route() -> Option<String> {
    #[cfg(target_os = "linux")]
    {
        let routes = std::fs::read_to_string("/proc/net/route").ok()?;
        let key = route_key(&routes)?;
        // UDP connect performs a local route lookup, without transmitting data.
        let socket = std::net::UdpSocket::bind("0.0.0.0:0").ok()?;
        socket.connect("192.0.2.1:9").ok()?;
        Some(format!("{key}/{}", socket.local_addr().ok()?.ip()))
    }
    #[cfg(not(target_os = "linux"))]
    None
}
#[cfg(any(test, target_os = "linux"))]
fn route_key(routes: &str) -> Option<String> {
    routes
        .lines()
        .filter_map(|line| {
            let mut f = line.split_whitespace();
            let name = f.next()?;
            if f.next()? != "00000000" {
                return None;
            }
            let gateway = f.next()?;
            let flags = u32::from_str_radix(f.next()?, 16).ok()?;
            if flags & 1 == 0 {
                return None;
            }
            Some((f.nth(2)?.parse::<u32>().ok()?, name, gateway))
        })
        .min()
        .map(|(_, n, g)| format!("{n}/{g}"))
}
#[test]
fn route_ignores_metric_noise_and_down_links() {
    let routes =
        "en0 00000000 01 0000 0 0 1\nwl0 00000000 02 0003 0 0 20\nen1 00000000 03 0003 0 0 10";
    assert_eq!(route_key(routes).as_deref(), Some("en1/03"));
    assert_eq!(route_key(routes), route_key(&routes.replace("20", "21")));
    assert_ne!(route_key(routes), route_key(&routes.replace("20", "2")));
}

pub(super) fn apply_message(
    state: &mut SessionState,
    message: &ServerMessage,
    webrtc: &gst::Element,
) {
    if state.is_terminal() {
        return;
    }
    match message {
        ServerMessage::Detached => *state = SessionState::Detached,
        ServerMessage::Offer { sdp } => {
            // Only the state moves here. The answer is produced by `webrtcbin` and
            // sent by the caller, which is where the signalling socket is in reach —
            // see `answer_offer`. This used to be the *whole* handling of an offer,
            // which is why nothing ever streamed.
            *state = SessionState::Negotiating;
            let _ = sdp;
            let _ = webrtc;
        }
        ServerMessage::Ice {
            candidate,
            mline_index,
        } => {
            if !state.is_terminal() {
                // A two-element array, matching the signal's arity. The
                // single-argument form aborts inside GLib rather than
                // returning an error.
                // No `let _ =`: the signal returns unit, so binding it is
                // noise.
                webrtc.emit_by_name::<()>("add-ice-candidate", &[&mline_index, &candidate]);
            }
        }
        ServerMessage::ContainerDied { exit_code } => {
            *state = SessionState::Ended {
                exit_code: *exit_code,
            };
        }
        ServerMessage::Bandwidth(_)
        | ServerMessage::Timing { .. }
        | ServerMessage::Rumble { .. } => {}
        ServerMessage::PipelineError => {
            *state = SessionState::Failed {
                reason: "Die Pipeline des Servers ist fehlgeschlagen.".to_string(),
            };
        }
        ServerMessage::Error { message } => {
            *state = SessionState::Failed {
                reason: message.clone(),
            };
        }
    }
}

/// The websocket, and everything that crosses it.
pub(super) struct SignalingSession {
    pub(super) endpoint: streamarr_desktop_player::game_session::ResolvedEndpoint,
    pub(super) server_override: Option<String>,
    pub(super) codec: String,
    pub(super) access: Option<ReconnectAccess>,
}

/// Connects, and reconnects while that is the right thing to do.
///
/// # Why the receiver is owned here
///
/// `std::sync::mpsc::Receiver` is `Send` but **not `Sync`**. A `&Receiver`
/// held across an `await` makes the surrounding future non-`Send`, and
/// `runtime.spawn` refuses it — the compiler said so, twice, in two different
/// shapes. So the whole dial-and-pump loop lives *inside* this function,
/// which owns the receiver: `try_recv` borrows it only for the instant it
/// takes to copy a message out, so no borrow is alive at an await point.
///
/// # Why the retry decision is not made here
///
/// `ReconnectPolicy` in the core owns it, including the rule that matters
/// most: **a container that exited is never retried**, because a retry would
/// launch a second game for a session the user believes is over. This
/// function carries the verdict out and waits the delay the policy chose;
/// re-implementing the backoff here would be a second policy that could
/// disagree with the tested one.
pub(super) async fn signaling_loop(
    session: SignalingSession,
    mut outbound: tokio::sync::mpsc::UnboundedReceiver<String>,
    inbound: std::sync::mpsc::Sender<ServerMessage>,
    state: Arc<Mutex<SessionState>>,
    restart: Arc<tokio::sync::Notify>,
    warming: Option<Arc<std::sync::atomic::AtomicBool>>,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    use streamarr_desktop_player::game_session::{GameSession, LaunchResponse};
    use streamarr_desktop_player::signaling::{ReconnectDecision, ReconnectPolicy};

    let SignalingSession {
        endpoint,
        server_override,
        codec,
        access,
    } = session;
    let url = endpoint.url;
    let ticket = endpoint.ticket.unwrap_or_default();
    // The policy needs a session, because "is anything left to reconnect to"
    // is a question about the session's state and nothing else can answer it.
    let launch = LaunchResponse {
        session_id: access
            .as_ref()
            .map(|a| a.session_id.clone())
            .unwrap_or_else(|| {
                url.split('?')
                    .next()
                    .unwrap_or_default()
                    .rsplit('/')
                    .next()
                    .unwrap_or_default()
                    .to_owned()
            }),
        websocket_url: url.clone(),
        ws_ticket: ticket.clone(),
        ice_servers: Vec::new(),
    };
    let policy = ReconnectPolicy::default();
    let mut attempt = 1u32;

    loop {
        if state.lock().unwrap().is_terminal() {
            return Ok(());
        }
        let trial = warming
            .as_ref()
            .is_some_and(|v| v.load(std::sync::atomic::Ordering::Acquire));
        let renewed = match (&access, attempt) {
            (Some(access), _) if trial => access.renew().await,
            (Some(access), 2..) => access.renew().await,
            _ => Ok(ticket.clone()),
        };
        let dropped = match renewed {
            Err(false) => {
                let mut guard = state.lock().unwrap();
                if !guard.is_terminal() {
                    *guard = SessionState::Detached;
                }
                return Ok(());
            }
            Err(true) => Some("Ticket vorübergehend nicht verfügbar".into()),
            Ok(current) => {
                if attempt > 1 {
                    let mut guard = state.lock().unwrap();
                    if guard.is_terminal() {
                        return Ok(());
                    }
                    *guard = SessionState::Connecting;
                    // ICE, SDP and input queued for a dead socket are obsolete.
                    while outbound.try_recv().is_ok() {}
                }
                let mut target = tauri::Url::parse(&url)?;
                if trial {
                    target.query_pairs_mut().append_pair("handoff", "true");
                }
                let connection = dial_and_pump(
                    target.as_str(),
                    &current,
                    &mut outbound,
                    &inbound,
                    &state,
                    server_override.as_deref(),
                    &codec,
                );
                // Only the standalone live check runs without app access.
                let drop_after = if access.is_none() && attempt == 1 {
                    std::env::var("GAME_DROP_AFTER")
                        .ok()
                        .and_then(|s| s.parse::<u64>().ok())
                        .filter(|s| *s > 0)
                } else {
                    None
                };
                if let Some(seconds) = drop_after {
                    tokio::time::timeout(std::time::Duration::from_secs(seconds), connection)
                        .await
                        .unwrap_or_else(|_| Some("Testunterbrechung".into()))
                } else {
                    tokio::select! {
                        result=connection=>result,
                        _=restart.notified()=>Some("Spielverbindung erneuern".into())
                    }
                }
            }
        };

        if warming
            .as_ref()
            .is_some_and(|v| v.load(std::sync::atomic::Ordering::Acquire))
        {
            return Ok(());
        }
        // The stream ended for a reason of its own — the server said so, or
        // the user stopped it. Nothing left to retry.
        if state.lock().map(|s| s.is_terminal()).unwrap_or(true) {
            return Ok(());
        }

        let session = GameSession::from_launch(&url, &launch).map_err(|e| e.to_string())?;
        match policy.decide(&session, attempt, dropped.is_some()) {
            ReconnectDecision::Retry {
                after,
                attempt: next,
            } => {
                log::warn!(
                    "Verbindung verloren ({:?}) — neuer Versuch in {after:?}",
                    dropped
                );
                if let Ok(mut guard) = state.lock() {
                    if !guard.is_terminal() {
                        *guard = SessionState::Connecting;
                    }
                }
                tokio::time::sleep(after).await;
                attempt = next;
            }
            ReconnectDecision::GiveUp(reason) => {
                log::warn!("Kein neuer Versuch: {}", reason.message());
                // Set from here only when the failure was ours; a terminal
                // server state explains the end better than "connection
                // failed" does, so it is left alone.
                if let Ok(mut guard) = state.lock() {
                    if !guard.is_terminal() {
                        *guard = SessionState::Failed {
                            reason: reason.message().to_string(),
                        };
                    }
                }
                return Ok(());
            }
        }
    }
}

/// One dial and message pump, until the connection ends.
///
/// Returns `Some(reason)` when the connection **dropped** — which is what
/// the retry policy asks about — and `None` when it ended because the server
/// or the user said so.
///
/// Borrows the receiver, and may do so because its caller owns it and this
/// function is awaited rather than spawned; see `signaling_loop`.
async fn dial_and_pump(
    url: &str,
    ticket: &str,
    outbound: &mut tokio::sync::mpsc::UnboundedReceiver<String>,
    inbound: &std::sync::mpsc::Sender<ServerMessage>,
    state: &Mutex<SessionState>,
    server_override: Option<&str>,
    codec: &str,
) -> Option<String> {
    use futures_util::{SinkExt, StreamExt};
    use tokio_tungstenite::tungstenite::client::IntoClientRequest;
    use tokio_tungstenite::tungstenite::http::HeaderValue;
    use tokio_tungstenite::tungstenite::Message;

    let Some(target) = dial_target(url, server_override) else {
        return Some("Die WebSocket-Adresse ist unbrauchbar.".to_string());
    };

    // Each fallible step answers `Some(reason)`: from the retry policy's point
    // of view a failed dial, a failed handshake and a dropped socket are the
    // same event — the connection is gone and another attempt may help.
    let build_and_dial = async {
        let mut request = url.to_string().into_client_request()?;
        {
            let headers = request.headers_mut();
            if codec == "av1" || codec == "hevc444" {
                headers.insert(
                    "x-streamarr-hevc",
                    HeaderValue::from_static(if codec == "av1" { "av1" } else { "444" }),
                );
            } else if codec != "h264"
                && ["vah265dec", "nvh265dec", "avdec_h265"]
                    .iter()
                    .any(|name| gst::ElementFactory::find(name).is_some())
            {
                headers.insert(
                    "x-streamarr-hevc",
                    HeaderValue::from_static(if codec == "hevc" { "force" } else { "1" }),
                );
            }
            headers.insert(
                "sec-websocket-protocol",
                HeaderValue::from_str(&subprotocol_header(ticket))?,
            );
            headers.insert(
                "authorization",
                HeaderValue::from_str(&format!("Bearer {ticket}"))?,
            );
        }

        // ALPN pinned to http/1.1: nginx prefers h2 when offered both, and a
        // WebSocket upgrade cannot happen over HTTP/2.
        let tls = native_tls::TlsConnector::builder()
            .request_alpns(WEBSOCKET_ALPN)
            .build()?;
        let tcp = tokio::net::TcpStream::connect(&target.connect_to).await?;
        tcp.set_nodelay(true)?;
        let tls_stream = tokio_native_tls::TlsConnector::from(tls)
            .connect(&target.host_header, tcp)
            .await?;
        let (ws, response) = tokio_tungstenite::client_async(request, tls_stream).await?;
        log::info!("Spielstream verbunden: HTTP {}", response.status());
        Ok::<_, Box<dyn std::error::Error + Send + Sync>>((ws, response))
    };

    let (mut ws, _response) =
        match tokio::time::timeout(std::time::Duration::from_secs(6), build_and_dial).await {
            Ok(Ok(pair)) => pair,
            Ok(Err(err)) => return Some(format!("Verbindung fehlgeschlagen: {err}")),
            Err(_) => return Some("Zeitüberschreitung beim Verbinden".into()),
        };

    loop {
        let incoming = tokio::select! {
            out = outbound.recv() => {
                let out = out?;
                if let Err(err) = ws.send(Message::Text(out)).await {
                    return Some(format!("Senden fehlgeschlagen: {err}"));
                }
                continue;
            }
            incoming = ws.next() => incoming,
        };
        let Some(message) = incoming else {
            // The socket closed without a close frame — a dropped connection,
            // which is exactly what the retry policy exists for.
            return Some("Die Verbindung wurde ohne Abschied geschlossen.".to_string());
        };
        match message {
            Ok(Message::Text(text)) => match ServerMessage::parse(&text) {
                // Record the acknowledgement before the following Close frame
                // can trigger reconnect or cleanup on the game thread.
                Some(ServerMessage::Detached) => {
                    *state.lock().unwrap() = SessionState::Detached;
                    return None;
                }
                Some(parsed) => {
                    if inbound.send(parsed).is_err() {
                        // The receiving side is gone: the game thread ended.
                        // Not a connection drop, so no retry.
                        return None;
                    }
                }
                None => log::debug!(
                    "unbekannte Nachricht: {}",
                    text.chars().take(120).collect::<String>()
                ),
            },
            Ok(Message::Close(frame)) => {
                // An explicit close is the server saying goodbye: the session
                // is over, and a retry would ask for a stream that no longer
                // exists.
                log::info!("Server hat die Verbindung geschlossen: {frame:?}");
                return None;
            }
            Ok(_) => {}
            Err(err) => return Some(format!("Verbindungsfehler: {err}")),
        }
    }
}
