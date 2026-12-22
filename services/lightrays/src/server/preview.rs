//! Read-only session previews shared across devices.

use super::auth;
use crate::runtime::launch::forbidden;
use crate::server::state::{AppState, Session};

use axum::{
    extract::{
        ws::{Message, WebSocketUpgrade},
        Path, State,
    },
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
};
use std::sync::Arc;
use std::time::{Duration, Instant};

const PREVIEW_INTERVAL: Duration = Duration::from_millis(167);

// Share the latest JPEG between concurrent cards and notification snapshots.
// Never touch the player, input, or inactivity lifecycle from a preview.
pub(super) async fn preview_frame(session: &Session, live: bool) -> Option<Vec<u8>> {
    let ttl = if live {
        Duration::from_millis(150)
    } else {
        Duration::from_secs(8)
    };
    let width = if live { 384 } else { 640 };
    let mut cached = session.preview.lock().await;
    if let Some((at, cached_width, frame)) = cached.as_ref() {
        if *cached_width <= width && at.elapsed() < ttl {
            return frame.clone();
        }
    }
    let stream = session.stream.clone();
    let at = Instant::now();
    let image = tokio::task::spawn_blocking(move || stream.preview(width))
        .await
        .ok()
        .flatten();
    *cached = Some((at, width, image.clone()));
    image
}

pub(super) async fn handle_preview(
    ws: WebSocketUpgrade,
    Path(id): Path<String>,
    headers: HeaderMap,
    State(state): State<Arc<AppState>>,
) -> impl IntoResponse {
    let cfg = &state.config;
    let principal = match auth::verify_ws_token(
        &headers,
        &cfg.jwt_secret,
        &cfg.jwt_audience,
        &format!("preview:{id}"),
    ) {
        Ok(p) if p.has_scope("lightrays:ws") => p,
        Ok(_) => return forbidden("Preview ticket required").into_response(),
        Err(e) => return e.into_response(),
    };
    let session = state.sessions.lock().await.get(&id).cloned();
    let Some(session) = session.filter(|s| s.owner_sub == principal.subject) else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let weak = Arc::downgrade(&session);
    ws.protocols(["lightrays"])
        .max_message_size(128)
        .max_frame_size(128)
        .on_upgrade(move |mut socket| async move {
            let mut tick = tokio::time::interval(PREVIEW_INTERVAL);
            tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            let deadline = tokio::time::sleep(Duration::from_secs(60));
            tokio::pin!(deadline);
            let mut last = None;
            loop {
                tokio::select! {
                    _ = &mut deadline => break,
                    msg = socket.recv() => {
                        if !matches!(msg, Some(Ok(Message::Ping(_) | Message::Pong(_)))) {
                            break;
                        }
                    }
                    _ = tick.tick() => {
                        let Some(session) = weak.upgrade() else { break };
                        let Some(frame) = preview_frame(&session, true).await else { continue };
                        if last.as_ref() == Some(&frame) {
                            continue;
                        }
                        last = Some(frame.clone());
                        let send = socket.send(Message::Binary(frame));
                        if !matches!(tokio::time::timeout(Duration::from_secs(2), send).await, Ok(Ok(()))) {
                            break;
                        }
                    }
                }
            }
        })
        .into_response()
}
