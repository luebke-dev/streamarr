//! Session discovery, scoped relay credentials, disconnect and idle expiry.

use super::auth;
use super::metrics;
use super::state;
use crate::config::runner::RunnerSettings;
use crate::runtime::launch::{build_ice_servers, forbidden};
use crate::server::state::{AppState, Session};

use anyhow::Result;
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
    Json,
};
use serde::Deserialize;
use std::collections::HashSet;
use std::sync::Arc;
use std::time::{Duration, Instant};

/// Minimum age a `coordinator-*` container must have before the periodic
/// reaper sweep will treat it as an orphan. Comfortably longer than a
/// launch takes to register the container in the session map, so a
/// just-created container is never mistaken for an orphan mid-launch.
const ORPHAN_SWEEP_MIN_AGE_SECS: i64 = 120;

/// Background task that reaps sessions idle longer than the configured
/// timeout, and — as a standing safety net — reconciles the actually
/// running `coordinator-*` containers against the in-memory session map so a
/// workload the map has lost track of (e.g. after a partial failure) can't
/// leak indefinitely.
pub(super) async fn session_timeout_reaper(state: Arc<AppState>) {
    loop {
        tokio::time::sleep(Duration::from_secs(60)).await;
        let timeout_secs = state.config.runner.get().session_timeout_secs;
        let expired: Vec<String> = {
            let sessions: Vec<(String, Arc<Session>)> = state
                .sessions
                .lock()
                .await
                .iter()
                .map(|(id, session)| (id.clone(), session.clone()))
                .collect();
            let mut expired = Vec::new();
            for (id, session) in sessions {
                // R-H1: never reap a session with a live WebRTC connection —
                // an actively-played session sends input over the data
                // channel (not the signalling WS), so WS-only activity
                // tracking would falsely time it out.
                let mut peers = session.peers.lock().await;
                if let Some(setup) = session.setup.as_ref() {
                    if setup.expired() {
                        setup.revoke();
                        peers.close();
                        expired.push(id);
                    }
                    continue;
                }
                if peers.len() > 0 || timeout_secs == 0 {
                    continue;
                }
                let last_activity = peers.clock.parking.map_or(session.created_at, |p| p.since);
                let input_idle = session.stream.seconds_since_input();
                if state::idle_remaining(
                    last_activity.elapsed().as_secs(),
                    input_idle,
                    timeout_secs,
                ) == Some(0)
                {
                    peers.close();
                    expired.push(id);
                }
            }
            expired
        };
        for sid in expired {
            log::info!(
                "Session {} idle-timed out after {}s — stopping",
                sid,
                timeout_secs
            );
            metrics::SESSIONS_IDLE_TIMEOUT_TOTAL.inc();
            state::stop_session(&state, &sid).await;
        }

        // Safety-net sweep: kill orphaned containers no live session owns.
        // The active set is rebuilt from the map *after* expiry handling so
        // just-stopped sessions aren't counted as active. `min_age` skips
        // containers younger than a launch window to avoid racing an
        // in-flight launch that hasn't registered its container yet.
        if let Some(runtime) = state.runtime.as_ref() {
            let active: HashSet<String> = state
                .sessions
                .lock()
                .await
                .values()
                .filter_map(|s| s.container_name.clone())
                .collect();
            let removed = runtime
                .reconcile_orphans(&active, ORPHAN_SWEEP_MIN_AGE_SECS)
                .await;
            if removed > 0 {
                log::warn!(
                    "Reaper reconciliation removed {removed} orphaned coordinator container(s)"
                );
            }
        }
    }
}

#[derive(Deserialize)]
pub(super) struct Relay {
    urls: String,
    username: String,
    credential: String,
    expires_at: u64,
}

pub(super) async fn handle_relay(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(relay): Json<Option<Relay>>,
) -> Result<Json<serde_json::Value>, StatusCode> {
    let owner = auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    )
    .map_err(|_| StatusCode::UNAUTHORIZED)?;
    if state.config.jwt_secret.is_empty() || !owner.has_scope(&format!("coordinator:relay:{id}")) {
        return Err(StatusCode::FORBIDDEN);
    }
    let session = state
        .sessions
        .lock()
        .await
        .get(&id)
        .cloned()
        .ok_or(StatusCode::NOT_FOUND)?;
    if session.owner_sub != owner.subject {
        return Err(StatusCode::NOT_FOUND);
    }
    let mut ice = build_ice_servers(&state.config.runner.get());
    if let Some(relay) = relay {
        let endpoint = relay
            .urls
            .strip_prefix("turn:")
            .ok_or(StatusCode::BAD_REQUEST)?;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let ttl = relay.expires_at.saturating_sub(now);
        if !(1..=3660).contains(&ttl)
            || !endpoint.split_once(':').is_some_and(|(host, port)| {
                !host.is_empty()
                    && host
                        .bytes()
                        .all(|c| c.is_ascii_alphanumeric() || b".-".contains(&c))
                    && port.parse::<u16>().is_ok_and(|p| p > 0)
            })
            || relay.username.is_empty()
            || relay.credential.is_empty()
        {
            return Err(StatusCode::BAD_REQUEST);
        }
        let uri = RunnerSettings::relay_uri("turn", endpoint, &relay.username, &relay.credential);
        *session.cloud_relay.lock().await = Some((Instant::now() + Duration::from_secs(ttl), uri));
        // A scoped lease replaces the LAN relay for this connection only.
        ice.retain(|entry| {
            entry["urls"]
                .as_str()
                .is_some_and(|url| url.starts_with("stun:"))
        });
        ice.push(serde_json::json!({"urls":relay.urls,"username":relay.username,"credential":relay.credential}));
    } else {
        // A reconnect starts with the local configuration. Never reuse
        // an earlier Cloud lease after opt-out or disconnect.
        *session.cloud_relay.lock().await = None;
    }
    Ok(Json(serde_json::json!({"ice_servers":ice})))
}

fn listed_for(principal: &auth::Principal, owner: &str) -> bool {
    principal.has_scope("coordinator:monitor")
        || (principal.has_scope("coordinator:list") && principal.subject == owner)
}

#[test]
fn monitoring_is_read_only_and_normal_lists_remain_private() {
    let mut viewer = auth::Principal {
        preview: None,
        subject: "sam".into(),
        scopes: vec!["coordinator:list".into(), "coordinator:preview".into()],
    };
    assert!(listed_for(&viewer, "sam"));
    assert!(!listed_for(&viewer, "other"));
    viewer.scopes = vec!["coordinator:monitor".into()];
    assert!(listed_for(&viewer, "other"));
    assert!(!viewer.can_access("other"));
}

pub(super) async fn handle_sessions(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
) -> impl IntoResponse {
    let owner = match auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    ) {
        Ok(p) if p.has_scope("coordinator:list") || p.has_scope("coordinator:monitor") => p,
        Ok(_) => return forbidden("Missing session list scope").into_response(),
        Err(e) => return e.into_response(),
    };
    let monitor = owner.has_scope("coordinator:monitor");
    if owner.has_scope("coordinator:builds") {
        if !monitor || state.config.jwt_secret.is_empty() {
            return StatusCode::FORBIDDEN.into_response();
        }
        if let Some(runtime) = &state.runtime {
            if let Ok(rows) = runtime.mounted_builds().await {
                return Json(serde_json::json!({"sessions":rows, "builds_checked":true}))
                    .into_response();
            }
        }
        return StatusCode::SERVICE_UNAVAILABLE.into_response();
    }
    let visible: Vec<_> = state
        .sessions
        .lock()
        .await
        .iter()
        .filter(|(_, s)| (!monitor || s.setup.is_none()) && listed_for(&owner, &s.owner_sub))
        .map(|(id, s)| (id.clone(), s.clone()))
        .collect();
    let mut sessions = Vec::new();
    let timeout = state.config.runner.get().session_timeout_secs;
    for (id, s) in visible {
        let (devices, parked, clock) = {
            let peers = s.peers.lock().await;
            let devices = if monitor {
                peers.len()
            } else {
                peers.owner_count()
            };
            (devices, peers.is_parked(), peers.clock)
        };
        let input_idle = s.stream.seconds_since_input();
        let mut row = serde_json::json!({
            "session_id": id, "media_id": s.media_id, "title": s.title, "devices": devices,
            "parked": parked, "input_idle_seconds": input_idle,
        });
        let now = Instant::now();
        row["play_seconds"] = clock.played_at(now).as_secs().into();
        if let Some(period) = clock.parking {
            let (elapsed, remaining) = period.seconds(now, input_idle, timeout);
            row["parked_seconds"] = elapsed.into();
            if let Some(seconds) = remaining {
                row["park_remaining_seconds"] = seconds.into();
            }
        }
        if !monitor {
            // Let the owner service recover profile reservations after a Redis restart.
            row["app_id"] = s.app_id.clone().into();
            if s.couch && s.stream.pad_count() > 1 {
                row["local_pads"] = s.stream.pad_count().into();
            }
        }
        if monitor {
            row["user_id"] = s.owner_sub.clone().into();
            if let Some(version) = s.managed_version {
                row["build_attempt"] = version.to_string().into();
            }
            row["target_kbps"] = s.bitrate_kbps.into();
            row["capture"] = s.stream.frames.capture_name().into();
        } else if owner.has_scope("coordinator:preview") {
            if let Some(image) = super::preview::notification_frame(&s).await {
                row["preview"] = serde_json::Value::String(glib::base64_encode(&image).to_string());
            }
        }
        sessions.push(row);
    }
    if monitor {
        return Json(serde_json::json!({"sessions":sessions})).into_response();
    }
    Json(serde_json::json!({"sessions":sessions,"ice_servers":build_ice_servers(&state.config.runner.get())}))
        .into_response()
}

#[derive(Deserialize)]
pub(super) struct StopRequest {
    session_id: String,
    expected_parked: Option<bool>,
}

pub(super) async fn handle_stop(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    Json(req): Json<StopRequest>,
) -> impl IntoResponse {
    let principal = match auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    ) {
        Ok(principal) => principal,
        Err(e) => return e.into_response(),
    };

    let setup_stop = principal
        .subject
        .strip_prefix("setup-")
        .is_some_and(|id| id.len() == 32 && uuid::Uuid::parse_str(id).is_ok())
        && principal.has_scope("coordinator:end")
        && principal.has_scope(&format!("coordinator:installation:{}", req.session_id));
    let session = { state.sessions.lock().await.get(&req.session_id).cloned() };
    let Some(session) = session else {
        if setup_stop {
            if let Some(runtime) = state.runtime.as_deref() {
                if runtime.check_gone(&req.session_id).await.is_ok() {
                    // Safe to retry/discard, never proof of a successful test.
                    return Json(serde_json::json!({"status":"absent"})).into_response();
                }
            }
            return StatusCode::SERVICE_UNAVAILABLE.into_response();
        }
        return (
            StatusCode::NOT_FOUND,
            Json(serde_json::json!({"error": "Session not found"})),
        )
            .into_response();
    };
    if !principal.can_access(&session.owner_sub)
        || (session.setup.is_some() && (!setup_stop || principal.subject != session.owner_sub))
    {
        return forbidden("Not authorized for this session").into_response();
    }

    {
        let mut peers = session.peers.lock().await;
        // A previous client may still POST /stop when its socket closes.
        if peers.shared && !principal.has_scope("coordinator:end") {
            return Json(serde_json::json!({"status":"detached"})).into_response();
        }
        if !peers.close_if_unchanged(req.expected_parked) {
            return (
                StatusCode::CONFLICT,
                Json(serde_json::json!({"error": "Game connection state changed"})),
            )
                .into_response();
        }
    }
    let stopped = state::stop_session(&state, &req.session_id).await;
    if !stopped && session.managed_version.is_some() {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            "Cannot confirm workload shutdown",
        )
            .into_response();
    }
    Json(serde_json::json!({"status": "stopped"})).into_response()
}
