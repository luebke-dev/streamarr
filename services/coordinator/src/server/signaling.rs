//! WebRTC signaling, per-peer input and reconnection lifecycle.

use super::auth;
use super::gpu::server_gpu_percent;
use super::metrics;
use super::state;
use crate::runtime::launch::forbidden;
use crate::server::auth::WsAuthQuery;
use crate::server::state::{AppState, Session};
use crate::stream::{SignalingMessage, StreamSession};

use axum::{
    extract::{
        ws::{Message, WebSocket, WebSocketUpgrade},
        Path, Query, State,
    },
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
    Json,
};
use futures::{SinkExt, StreamExt};
use serde::Deserialize;
use std::sync::Arc;
use std::time::{Duration, Instant};

pub(super) async fn handle_ws_upgrade(
    ws: WebSocketUpgrade,
    Path(session_id): Path<String>,
    Query(query): Query<WsAuthQuery>,
    headers: HeaderMap,
    State(state): State<Arc<AppState>>,
) -> impl IntoResponse {
    let principal = match auth::verify_ws_token(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
        &session_id,
    ) {
        Ok(principal) => principal,
        Err(e) => return e.into_response(),
    };

    let session = { state.sessions.lock().await.get(&session_id).cloned() };
    let Some(session) = session else {
        return (
            StatusCode::NOT_FOUND,
            Json(serde_json::json!({"error": "Session not found"})),
        )
            .into_response();
    };
    let guest = if principal.has_scope("coordinator:guest") {
        if !principal.has_scope("coordinator:ws") || principal.scopes.len() != 2 {
            return forbidden("Invalid party ticket scope").into_response();
        }
        let Ok(ticket) = uuid::Uuid::parse_str(&principal.subject) else {
            return forbidden("Invalid party ticket").into_response();
        };
        Some(ticket)
    } else {
        None
    };
    if guest.is_none() && !principal.can_access(&session.owner_sub) {
        return forbidden("Not authorized for this session").into_response();
    }

    let preference = match query.codecs.as_deref() {
        Some(codecs) => crate::pipeline::encoder::VideoPreference::from_client(codecs, |codec| {
            session.stream.frames.available(codec)
        }),
        None => crate::pipeline::encoder::VideoPreference::from_header(
            headers.get("x-streamarr-hevc").map(|v| v.as_bytes()),
        ),
    };
    let takeover = principal.has_scope("coordinator:takeover");
    let shared = takeover || principal.has_scope("coordinator:join");
    if shared && principal.subject != session.owner_sub {
        return forbidden("Only the owner can join").into_response();
    }
    ws.protocols(["coordinator"])
        .on_upgrade(move |socket| {
            let access = PeerAccess {
                shared: shared || guest.is_some(),
                takeover,
                guest,
            };
            handle_websocket(socket, session_id, state, preference, access, query)
        })
        .into_response()
}

struct PeerAccess {
    shared: bool,
    takeover: bool,
    guest: Option<uuid::Uuid>,
}

async fn handle_websocket(
    socket: WebSocket,
    session_id: String,
    state: Arc<AppState>,
    preference: crate::pipeline::encoder::VideoPreference,
    PeerAccess {
        shared,
        mut takeover,
        guest,
    }: PeerAccess,
    query: WsAuthQuery,
) {
    let bounds = query.fit_width.zip(query.fit_height);
    let instance = query
        .instance
        .and_then(|id| uuid::Uuid::parse_str(&id).ok());
    let (mut ws_tx, mut ws_rx) = socket.split();

    // Look up session
    let session = { state.sessions.lock().await.get(&session_id).cloned() };

    let session = match session {
        Some(s) => s,
        None => {
            let _ = ws_tx
                .send(Message::Text(
                    serde_json::json!({"error": "Session not found"}).to_string(),
                ))
                .await;
            return;
        }
    };

    let Ok(mut peer) = session.stream.peer(bounds.filter(|_| shared)) else {
        return;
    };
    let mut peers = session.peers.lock().await;
    let handoff = guest.is_none() && query.handoff == Some(true) && instance.is_some();
    let admission = if let Some(ticket) = guest {
        peers
            .enter_guest(ticket, &session.stream)
            .map(|(id, rx, pad)| {
                peer.register_guest(id, pad);
                (id, rx)
            })
    } else {
        let admission = peers.enter_instance(shared, instance, handoff);
        if let Some((id, _)) = &admission {
            peer.register_inputs(*id, takeover, &session_id);
        }
        admission
    };
    drop(peers);
    let Some((id, mut disconnected)) = admission else {
        let _ = ws_tx
            .send(Message::Text(
                serde_json::json!({"error":"session already has an active stream"}).to_string(),
            ))
            .await;
        return;
    };
    let mut compositor_error = session.compositor_error.clone();
    log::info!("WebSocket connected for session {}", session_id);
    if session
        .had_first_connect
        .swap(true, std::sync::atomic::Ordering::Relaxed)
    {
        metrics::WS_RECONNECTS_TOTAL.inc();
    }

    *session.last_activity_at.lock().await = Instant::now();

    // Clone the container death watcher
    let mut container_dead_rx = session.container_dead_rx.clone();

    // Pipeline error watcher — the GStreamer bus-watch threads fire this
    // on a fatal ERROR/EOS (or a failed resize rebuild) so we tear the
    // session down instead of streaming a frozen frame (R-M3/R-M4/R-M6).
    let (pipeline_error_tx, mut pipeline_error_rx) = tokio::sync::watch::channel(false);
    peer.set_error_sender(pipeline_error_tx);

    // Create signaling channel
    let (sig_tx, mut sig_rx) = tokio::sync::mpsc::unbounded_channel();

    // Start WebRTC pipeline (blocking GStreamer operation)
    let stream = peer.clone();
    let audio = session.audio.as_ref().map(|a| a.endpoint.clone());
    let bitrate = query
        .start_kbps
        .filter(|v| (1000..=150000).contains(v))
        .unwrap_or(session.bitrate_kbps);
    let gcc = query.gcc.unwrap_or(false);
    let motion = query.motion.unwrap_or(false);
    let busy = server_gpu_percent(&session.stream.render_node())
        .await
        .is_some_and(|p| p >= 90);
    let runner = state.config.runner.get();
    let stun_server = runner.stun_server.clone();
    let turn_server = session
        .cloud_relay
        .lock()
        .await
        .take()
        .filter(|(until, _)| *until > Instant::now())
        .map(|(_, uri)| uri)
        .unwrap_or_else(|| runner.turn_gstreamer_url());

    let webrtc_result = tokio::task::spawn_blocking(move || {
        stream.set_video_preference(
            preference,
            gcc,
            busy,
            motion,
            query.prefer_lan == Some(true),
        );
        stream.start_webrtc(bitrate, audio, &stun_server, &turn_server, sig_tx)
    })
    .await;

    // A client negotiating optional codecs can reconnect with H.264.
    let encoder_failure = if query.codecs.is_some()
        && preference != crate::pipeline::encoder::VideoPreference::H264
    {
        PeerExit::Disconnected
    } else {
        PeerExit::Failed
    };
    if !matches!(webrtc_result, Ok(Ok(()))) {
        metrics::WEBRTC_FAILURES_TOTAL.inc();
        log::error!("WebRTC start failed: {webrtc_result:?}");
        let _ = ws_tx
            .send(Message::Text(
                serde_json::json!({"error":"WebRTC start failed"}).to_string(),
            ))
            .await;
        finish_peer(state, session, session_id, id, peer, encoder_failure, None).await;
        return;
    }
    metrics::WEBRTC_CONNECTIONS_TOTAL.inc();
    metrics::WEBRTC_CONNECTIONS_ACTIVE.inc();

    // Periodic ping keeps the signalling WebSocket alive through proxies
    // (Cloudflare drops idle WebSockets after ~100 s). Once WebRTC has
    // connected and input flows over the data channel, the signalling WS
    // goes silent and would otherwise be reaped, killing resize and the
    // session along with it.
    let mut ping_interval = tokio::time::interval(std::time::Duration::from_secs(25));
    ping_interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    // Skip the immediate first tick — we don't need to ping at t=0.
    ping_interval.tick().await;

    // Set when the message loop breaks because of a fatal pipeline error,
    // so the post-loop cleanup skips the reconnect grace window.
    let mut exit = PeerExit::Disconnected;
    let mut limits = None;

    let mut feedback = tokio::time::interval(std::time::Duration::from_millis(8));
    feedback.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut timing = tokio::time::interval(Duration::from_secs(1));
    timing.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    timing.reset();
    let ready_timeout = tokio::time::sleep(Duration::from_secs(30));
    tokio::pin!(ready_timeout);
    let mut waiting = shared || handoff;
    // Message loop: multiplex between browser→server, GStreamer→browser, and container death
    loop {
        tokio::select! {
            _ = disconnected.changed() => {
                let _ = ws_tx.send(Message::Text(r#"{"type":"detached"}"#.into())).await;
                // Older desktop players treat a missing Close frame as a network loss.
                let _ = ws_tx.send(Message::Close(None)).await;
                break;
            }
            _ = compositor_error.changed() => {exit=PeerExit::Failed;break;}
            _ = &mut ready_timeout, if waiting => {break;}
            msg = ws_rx.next() => {
                match msg {
                    Some(Ok(Message::Text(text))) => {
                        *session.last_activity_at.lock().await = Instant::now();
                        if text.starts_with(r#"{"type":"idle_limits","#) {
                            if let Ok(value) = serde_json::from_str::<IdleLimits>(&text) {
                                if guest.is_none() {limits = Some(value);}
                            }
                            continue;
                        }
                        // This socket is already authenticated for this exact game.
                        // A deliberate detach releases only this peer. The idle reaper
                        // owns the game's lifetime until a client resumes it.
                        if text == r#"{"type":"keep_active"}"# {
                            peer.release_inputs();
                            if guest.is_none() { exit = PeerExit::KeepActive; }
                            let _ = ws_tx.send(Message::Text(r#"{"type":"detached"}"#.into())).await;
                            let _ = ws_tx.send(Message::Close(None)).await;
                            break;
                        }
                        if text == r#"{"type":"ready"}"# || (waiting && serde_json::from_str::<serde_json::Value>(&text)
                            .is_ok_and(|msg| msg["type"] == "ready")) {
                            waiting=false;
                            if handoff {
                                session.peers.lock().await.ready(id);
                            }
                            if takeover {
                                let peers=session.peers.lock().await;
                                peer.take_inputs();
                                peers.takeover(id);
                                takeover=false;
                            }
                        } else {
                            handle_ws_message(&text, &session, &state, &peer, guest.is_some());
                        }
                    }
                    Some(Ok(Message::Ping(_) | Message::Pong(_))) => {
                        // axum auto-replies to Ping with Pong; nothing to do for Pong replies to our pings.
                    }
                    Some(Ok(Message::Close(_))) | None => break,
                    Some(Err(e)) => {
                        log::warn!("WebSocket error: {}", e);
                        break;
                    }
                    _ => {}
                }
            }
            _ = timing.tick() => {
                if guest.is_some() && !session.peers.lock().await.seats.active(id, Instant::now()) {
                    let _ = ws_tx.send(Message::Text(r#"{"type":"detached"}"#.into())).await;
                    break;
                }
                if ws_tx.send(Message::Text(peer.timing_report())).await.is_err() { break; }
            }
            _ = feedback.tick() => {
                let feedback_pad = if guest.is_some() {
                    let Some(pad) = session.stream.guest_pad(id) else { continue };
                    Some(pad)
                }
                    else if session.stream.controller_lent() { continue } else if session.stream.party_active() {Some(0)} else {None};
                for msg in session.stream.feedback(feedback_pad) {
                    if ws_tx.send(Message::Text(msg)).await.is_err() { break; }
                }
            }
            sig = sig_rx.recv() => {
                match sig {
                    Some(SignalingMessage::Bandwidth(kbps)) => {
                        let json = serde_json::json!({"type":"bandwidth","kbps":kbps}).to_string();
                        if ws_tx.send(Message::Text(json)).await.is_err() { break; }
                    }
                    Some(SignalingMessage::SdpOffer(sdp)) => {
                        let json = serde_json::json!({"type": "offer", "sdp": sdp}).to_string();
                        if ws_tx.send(Message::Text(json)).await.is_err() {
                            break;
                        }
                    }
                    Some(SignalingMessage::IceCandidate { mline_index, candidate }) => {
                        let json = serde_json::json!({
                            "type": "ice",
                            "candidate": candidate,
                            "sdpMLineIndex": mline_index,
                        }).to_string();
                        if ws_tx.send(Message::Text(json)).await.is_err() {
                            break;
                        }
                    }
                    None => break,
                }
            }
            _ = container_dead_rx.changed() => {
                let exit_code = *container_dead_rx.borrow_and_update();
                if let Some(code) = exit_code {
                    log::info!("Container died for session {} (exit code {}) — notifying client", session_id, code);
                    let json = serde_json::json!({
                        "type": "container_died",
                        "exit_code": code,
                    }).to_string();
                    let _ = ws_tx.send(Message::Text(json)).await;
                    break;
                }
            }
            _ = pipeline_error_rx.changed() => {
                if *pipeline_error_rx.borrow_and_update() {
                    log::warn!("Pipeline error for session {} — tearing down", session_id);
                    let json = serde_json::json!({ "type": "pipeline_error" }).to_string();
                    let _ = ws_tx.send(Message::Text(json)).await;
                    exit = encoder_failure;
                    break;
                }
            }
            _ = ping_interval.tick() => {
                if ws_tx.send(Message::Ping(Vec::new())).await.is_err() {
                    break;
                }
            }
        }
    }

    metrics::WEBRTC_CONNECTIONS_ACTIVE.dec();
    log::info!("WebSocket closed for session {}", session_id);
    finish_peer(state, session, session_id, id, peer, exit, limits).await;
}

#[derive(Deserialize)]
struct IdleLimits {
    game_minutes: u16,
    twitch_minutes: u16,
}

impl IdleLimits {
    fn delays(&self, game: Option<u64>, twitch: u64) -> (Option<u64>, u64) {
        let desired = u64::from(self.game_minutes.clamp(1, 60)) * 60;
        let lifetime = desired.min(game.unwrap_or(desired));
        (
            Some(lifetime),
            twitch
                .min(u64::from(self.twitch_minutes) * 60)
                .min(lifetime),
        )
    }
}

#[test]
fn disconnected_limits_never_extend_the_host_or_game_deadline() {
    let limits = IdleLimits {
        game_minutes: 20,
        twitch_minutes: 10,
    };
    assert_eq!(limits.delays(Some(3600), 3600), (Some(1200), 600));
    assert_eq!(limits.delays(Some(300), 3600), (Some(300), 300));
    assert_eq!(limits.delays(None, 30), (Some(1200), 30));
    assert_eq!(limits.delays(Some(0), 3600), (Some(0), 0));
    let now = IdleLimits {
        game_minutes: 60,
        twitch_minutes: 0,
    };
    assert_eq!(now.delays(None, 3600), (Some(3600), 0));
}

enum PeerExit {
    Disconnected,
    Failed,
    KeepActive,
}

impl PeerExit {
    fn cleanup_delay(self, grace: u64) -> Option<u64> {
        match self {
            Self::Disconnected => Some(grace),
            Self::Failed => Some(0),
            Self::KeepActive => None,
        }
    }
}

#[test]
fn explicit_keep_skips_short_disconnect_cleanup_only() {
    assert_eq!(PeerExit::Disconnected.cleanup_delay(30), Some(30));
    assert_eq!(PeerExit::Failed.cleanup_delay(30), Some(0));
    assert_eq!(PeerExit::KeepActive.cleanup_delay(30), None);
}

async fn finish_peer(
    state: Arc<AppState>,
    session: Arc<Session>,
    session_id: String,
    id: u64,
    peer: StreamSession,
    exit: PeerExit,
    limits: Option<IdleLimits>,
) {
    peer.release_inputs();
    let _ = tokio::task::spawn_blocking(move || peer.stop_webrtc_pipeline()).await;
    let mut peers = session.peers.lock().await;
    // Only the owner can change idle limits or request immediate teardown.
    // A guest encoder failure on an otherwise parked game is a disconnect.
    let exit = if peers.is_guest(id) {
        // A claim could have raced with stopping the encoder. Revoke
        // once more while holding the same lock as the seat change.
        session.stream.revoke_guest(id);
        PeerExit::Disconnected
    } else {
        exit
    };
    let Some(generation) = peers.leave(id) else {
        return;
    };
    // Count idle time from the last departure, even after a long input-free session.
    *session.last_activity_at.lock().await = Instant::now();
    session.stream.release_gamepad();
    drop(peers);
    let runner = state.config.runner.get();
    let game = exit.cleanup_delay(runner.reconnect_grace_secs);
    let twitch = runner.twitch_grace_secs;
    let (delay, twitch_delay) = limits.map_or((game, twitch), |l| l.delays(game, twitch));
    // Stop only this broadcast if the last device stays away. Rejoining
    // invalidates both timers, even if it immediately disconnects again.
    if delay.is_none_or(|d| twitch_delay < d) {
        let weak = Arc::downgrade(&session);
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_secs(twitch_delay)).await;
            if let Some(session) = weak.upgrade() {
                let mut slot = session.twitch.lock().await;
                if session.peers.lock().await.unattended(generation) && slot.take().is_some() {
                    log::info!("Twitch stopped after {twitch_delay}s without a player");
                }
            }
        });
    }
    let Some(delay) = delay else { return };
    tokio::spawn(async move {
        tokio::time::sleep(Duration::from_secs(delay)).await;
        if session.peers.lock().await.expire(generation) {
            state::stop_session(&state, &session_id).await;
        }
    });
}

fn handle_ws_message(
    text: &str,
    session: &Session,
    state: &Arc<AppState>,
    peer: &StreamSession,
    guest: bool,
) {
    let data: serde_json::Value = match serde_json::from_str(text) {
        Ok(v) => v,
        Err(_) => {
            log::warn!("Ignoring invalid signaling payload ({} bytes)", text.len());
            return;
        }
    };

    let msg_type = data.get("type").and_then(|v| v.as_str()).unwrap_or("");

    if guest
        && !matches!(msg_type, "answer" | "ice" | "quality" | "keyframe")
        && !crate::input::is_gamepad_message(msg_type)
    {
        return;
    }
    match msg_type {
        "answer" => {
            let sdp = data.get("sdp").and_then(|v| v.as_str()).unwrap_or("");
            if let Err(e) = peer.set_remote_answer(sdp) {
                log::error!("Failed to set remote answer: {}", e);
            }
        }
        "ice" => {
            let mline_index = data
                .get("sdpMLineIndex")
                .and_then(|v| v.as_u64())
                .unwrap_or(0) as u32;
            let candidate = data.get("candidate").and_then(|v| v.as_str()).unwrap_or("");
            if let Err(e) = peer.add_ice_candidate(mline_index, candidate) {
                log::error!("Failed to add ICE candidate: {}", e);
            }
        }
        "quality" => {
            if let (Some(kbps @ 1000..=150000), Some(fps @ 15..=240)) =
                (data["bitrate"].as_u64(), data["fps"].as_u64())
            {
                peer.tune_peer(kbps as u32, fps as u32);
                if let Some(scale @ (50 | 67 | 80 | 100)) = data["scale"].as_u64() {
                    peer.scale_encoder(scale as u32);
                }
            }
        }
        "keyframe" => {
            peer.request_keyframe();
        }
        "resize" => {
            let width = data.get("width").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
            let height = data.get("height").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
            if width > 0 && height > 0 {
                // In sway mode, live-resize the in-container compositor's
                // output so the Steam UI re-lays-out at the new size —
                // gamescope pins -W/-H at launch and can't. Fire-and-forget:
                // if it fails the UI just keeps its previous layout while the
                // stream rebuild below still applies.
                if session.uses_sway {
                    if let (Some(runtime), Some(container)) =
                        (state.runtime.clone(), session.container_name.clone())
                    {
                        tokio::spawn(async move {
                            if let Err(e) = runtime.resize(&container, width, height).await {
                                log::warn!("sway output resize failed: {e}");
                            }
                        });
                    }
                }
                // Run on a blocking worker so the signalling loop stays
                // responsive (pings, ICE forwarding, container-died, the
                // next WS message) while GStreamer rebuilds the pipeline.
                // change_resolution coalesces concurrent calls via
                // pending_target — multiple rapid resize messages collapse
                // to at most one extra rebuild.
                let stream = peer.clone();
                tokio::task::spawn_blocking(move || {
                    if let Err(e) = stream.change_resolution(width, height) {
                        log::warn!("Resolution change failed: {}", e);
                    }
                });
            }
        }
        // Keep fallback input on the same rate budget and idle tracking as WebRTC.
        kind if matches!(
            kind,
            "key" | "mousemove" | "mouseabs" | "mousebutton" | "wheel"
        ) || crate::input::is_gamepad_message(kind) =>
        {
            peer.send_input(text);
        }
        _ => {
            log::warn!("Unknown WS message type: {}", msg_type);
        }
    }
}
