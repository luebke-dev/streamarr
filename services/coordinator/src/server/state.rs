//! Session map and shared application state.
//!
//! `AppState` is the cloned-by-Arc container threaded through every HTTP
//! and WebSocket handler. `Session` owns the per-launch resources (stream
//! pipeline, container, PulseAudio module) that need to be cleaned up on
//! stop or idle timeout.

use crate::config::ServerConfig;
use crate::runtime::Runtime;
use crate::server::metrics;
use crate::stream::pulse;
use crate::stream::StreamSession;

use std::collections::{HashMap, HashSet};
use std::sync::atomic::AtomicBool;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::Mutex;

/// Account for the interval between accepting a launch and inserting the
/// finished session. Docker and Kubernetes can both take seconds to start.
#[derive(Default)]
pub struct Launches(std::sync::Mutex<HashSet<(String, String)>>);

pub struct LaunchSlot<'a> {
    launches: &'a Launches,
    key: (String, String),
}

impl Drop for LaunchSlot<'_> {
    fn drop(&mut self) {
        self.launches
            .0
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&self.key);
    }
}

impl Launches {
    /// Called while holding the session map. The guard owns no lock across
    /// awaits and releases the reservation on error or task cancellation.
    pub fn reserve(
        &self,
        user: &str,
        app_id: Option<&str>,
        title: &str,
        (global, per_user): (usize, usize),
        limits: &crate::config::runner::RunnerSettings,
    ) -> Result<LaunchSlot<'_>, &'static str> {
        let key = (
            user.to_owned(),
            app_id.map_or_else(|| format!("title:{title}"), |id| format!("id:{id}")),
        );
        let mut pending = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if pending.contains(&key) {
            return Err("this game is already starting");
        }
        if limits.max_sessions_global > 0 && global + pending.len() >= limits.max_sessions_global {
            return Err("global concurrent session limit reached");
        }
        if limits.max_sessions_per_user > 0
            && per_user + pending.iter().filter(|(who, _)| who == user).count()
                >= limits.max_sessions_per_user
        {
            return Err("per-user concurrent session limit reached");
        }
        pending.insert(key.clone());
        Ok(LaunchSlot {
            launches: self,
            key,
        })
    }
}

pub struct AppState {
    pub(super) preview_encoders: super::preview::Budget,
    pub media_encoders: std::sync::OnceLock<HashSet<String>>,
    pub launches: Launches,
    pub twitch_control: Mutex<()>,
    pub config: ServerConfig,
    pub sessions: Mutex<HashMap<String, Arc<Session>>>,
    /// Pluggable container runtime. `None` means no backend was
    /// available at startup (Docker daemon down, no kube cluster) and
    /// launch requests will fail fast.
    pub runtime: Option<Arc<dyn Runtime>>,
}

impl AppState {
    /// Direct actions are tied to both an owner and one session. A general
    /// administration token or a ticket for the preview websocket won't do.
    pub(crate) async fn owned_session(
        &self,
        headers: &axum::http::HeaderMap,
        id: &str,
        action: &str,
    ) -> Result<Arc<Session>, axum::http::StatusCode> {
        use axum::http::StatusCode;
        let principal =
            super::auth::verify_bearer(headers, &self.config.jwt_secret, &self.config.jwt_audience)
                .map_err(|(status, _)| status)?;
        if self.config.jwt_secret.is_empty()
            || !principal.has_scope(&format!("coordinator:{action}:{id}"))
        {
            return Err(StatusCode::FORBIDDEN);
        }
        let session = self
            .sessions
            .lock()
            .await
            .get(id)
            .filter(|s| s.owner_sub == principal.subject)
            .cloned()
            .ok_or(StatusCode::NOT_FOUND)?;
        if !super::installation::allowed(session.setup.as_ref(), &principal, action) {
            return Err(StatusCode::FORBIDDEN);
        }
        Ok(session)
    }
}

pub struct Session {
    pub(crate) setup: Option<super::installation::Gate>,
    pub(crate) managed_version: Option<uuid::Uuid>,
    pub(super) save_lease: Mutex<Option<super::saves::Lease>>,
    /// A later admin change only affects newly launched games.
    pub uses_sway: bool,
    pub couch: bool,
    /// XKB layout used at launch, even if the user's settings have changed.
    pub keyboard_layout: String,
    pub twitch: Mutex<Option<crate::stream::broadcast::Broadcast>>,
    /// Temporary URI for future peers only. Never written to the session listing.
    pub cloud_relay: Mutex<Option<(Instant, String)>>,
    pub stream: StreamSession,
    pub title: String,
    pub media_id: Option<String>,
    pub owner_sub: String,
    /// Persistent home shared by a user's games on the same profile.
    /// Only the same media target may replace an existing session.
    pub app_id: Option<String>,
    pub container_name: Option<String>,
    pub bitrate_kbps: u32,
    pub audio: Option<pulse::Audio>,
    pub sockets: Mutex<Option<crate::runtime::sockets::SessionSockets>>,
    /// Receives `Some(exit_code)` when the container exits.
    pub container_dead_rx: tokio::sync::watch::Receiver<Option<i64>>,
    pub created_at: Instant,
    pub peers: Mutex<Peers>,
    pub(super) preview: super::preview::Cache,
    pub snapshot: Mutex<()>,
    pub compositor_error: tokio::sync::watch::Receiver<bool>,
    pub had_first_connect: AtomicBool,
}

/// Only the last viewer starts a parking period. Report the same monotonic
/// deadline that the teardown task waits for, independent of input inactivity.
#[derive(Clone, Copy)]
pub(super) struct Parking {
    pub since: Instant,
    pub deadline: Option<Instant>,
}

/// The host reaps a session only when *both* the last connection and
/// last input are idle. A zero host limit disables this safety net.
pub(super) fn idle_remaining(idle: u64, since_input: i64, timeout: u64) -> Option<u64> {
    (timeout != 0).then(|| timeout.saturating_sub(idle.min(since_input.max(0) as u64)))
}

impl Parking {
    pub fn seconds(self, now: Instant, since_input: i64, timeout: u64) -> (u64, Option<u64>) {
        let elapsed = now.saturating_duration_since(self.since).as_secs();
        let remaining = self.deadline.map(|end| {
            end.duration_since(self.since)
                .as_secs()
                .saturating_sub(elapsed)
        });
        let host = idle_remaining(elapsed, since_input, timeout);
        (elapsed, remaining.into_iter().chain(host).min())
    }
}

/// One clock per session, including parties and device hand-offs.
#[derive(Default, Clone, Copy)]
pub(super) struct PlayClock {
    played: Duration,
    connected_since: Option<Instant>,
    pub parking: Option<Parking>,
}

impl PlayClock {
    fn connect(&mut self, now: Instant) {
        self.parking = None;
        self.connected_since.get_or_insert(now);
    }

    pub fn played_at(self, now: Instant) -> Duration {
        self.played
            + self
                .connected_since
                .map_or(Duration::ZERO, |start| now.saturating_duration_since(start))
    }

    pub fn park(&mut self, now: Instant, delay: Option<u64>) -> Option<Instant> {
        self.played = self.played_at(now);
        self.connected_since = None;
        let deadline = delay.map(|seconds| now + Duration::from_secs(seconds));
        self.parking = Some(Parking {
            since: now,
            deadline,
        });
        deadline
    }
}

#[derive(Default)]
pub struct Peers {
    pub(super) clock: PlayClock,
    generation: u64,
    pub shared: bool,
    pub(super) seats: super::party::Seats,
    pub(super) phones: super::phone::Phones,
    guests: HashSet<u64>,
    closed: bool,
    clients: HashMap<u64, tokio::sync::watch::Sender<bool>>,
    instances: HashMap<uuid::Uuid, u64>,
    // At most one outgoing transport per authenticated player slot.
    retiring: HashMap<u64, (u64, tokio::sync::watch::Sender<bool>)>,
}

impl Peers {
    // Input peers share the ID space with viewers, but never occupy a
    // display slot, advance a parking deadline or keep a game alive.
    pub(super) fn next_input_id(&mut self) -> u64 {
        debug_assert!(!self.is_parked());
        self.generation += 1;
        self.generation
    }

    pub(super) fn is_closed(&self) -> bool {
        self.closed
    }

    pub(super) fn is_guest(&self, id: u64) -> bool {
        self.guests.contains(&id)
    }

    pub(super) fn owner_count(&self) -> usize {
        self.clients.len() - self.guests.len()
    }

    // Personal device slots exclude party guests. Parking requires everyone to leave.
    pub(super) fn is_parked(&self) -> bool {
        self.clients.is_empty()
    }

    pub(super) fn revoke_guest(&self, stream: &StreamSession, id: u64) {
        if self.is_guest(id) {
            stream.revoke_guest(id);
            if let Some(tx) = self.clients.get(&id) {
                let _ = tx.send(true);
            }
        }
    }

    pub(super) fn enter_guest(
        &mut self,
        ticket: uuid::Uuid,
        stream: &StreamSession,
    ) -> Option<(u64, tokio::sync::watch::Receiver<bool>, Option<usize>)> {
        if self.closed {
            return None;
        }
        let id = self.generation + 1;
        let (pad, old) = self.seats.attach(ticket, id, Instant::now())?;
        if let Some(old) = old {
            self.revoke_guest(stream, old);
        }
        let (tx, rx) = tokio::sync::watch::channel(false);
        self.generation = id;
        self.clock.connect(Instant::now());
        self.clients.insert(id, tx);
        self.guests.insert(id);
        Some((id, rx, pad))
    }

    pub fn len(&self) -> usize {
        self.clients.len()
    }

    #[cfg(test)]
    pub fn enter(&mut self, shared: bool) -> Option<(u64, tokio::sync::watch::Receiver<bool>)> {
        self.enter_instance(shared, None, false)
    }

    // The WebSocket ticket has already authenticated the owner. An instance
    // identifies one player mount, never a user or an authorization grant.
    pub fn enter_instance(
        &mut self,
        shared: bool,
        instance: Option<uuid::Uuid>,
        handoff: bool,
    ) -> Option<(u64, tokio::sync::watch::Receiver<bool>)> {
        if self.closed {
            return None;
        }
        let replacing = instance.and_then(|key| self.instances.remove(&key));
        if let Some(old) = replacing {
            self.ready(old);
            if let Some(tx) = self.clients.remove(&old) {
                if handoff {
                    self.retiring.insert(self.generation + 1, (old, tx));
                } else {
                    let _ = tx.send(true);
                }
            }
        } else if self.owner_count() >= 2 || (!shared && self.owner_count() > 0) {
            return None;
        }
        self.shared |= shared;
        self.generation += 1;
        let (tx, rx) = tokio::sync::watch::channel(false);
        self.clock.connect(Instant::now());
        self.clients.insert(self.generation, tx);
        if let Some(key) = instance {
            self.instances.insert(key, self.generation);
        }
        Some((self.generation, rx))
    }

    pub fn ready(&mut self, id: u64) {
        if let Some((_, tx)) = self.retiring.remove(&id) {
            let _ = tx.send(true);
        }
    }

    pub fn takeover(&self, id: u64) {
        if self.clients.contains_key(&id) {
            for (&other, tx) in &self.clients {
                if other != id && !self.guests.contains(&other) {
                    let _ = tx.send(true);
                }
            }
        }
    }

    pub fn leave(&mut self, id: u64) -> Option<u64> {
        self.ready(id);
        self.retiring.retain(|_, (old, _)| *old != id);
        self.clients.remove(&id)?;
        if self.guests.remove(&id) {
            self.seats.leave(id);
        }
        self.instances.retain(|_, current| *current != id);
        if self.is_parked() {
            self.phones.clear();
        }
        (self.is_parked() && !self.closed).then_some(self.generation)
    }

    pub fn unattended(&self, generation: u64) -> bool {
        self.generation == generation && self.is_parked() && !self.closed
    }

    pub fn expire(&mut self, generation: u64) -> bool {
        if !self.unattended(generation) {
            return false;
        }
        self.close();
        true
    }

    // Check the state under the same lock as session admission. A rejoin must
    // invalidate an administrator's confirmation to stop a parked game.
    pub(super) fn close_if_unchanged(&mut self, expected_parked: Option<bool>) -> bool {
        if expected_parked.is_some_and(|expected| self.is_parked() != expected) {
            return false;
        }
        self.close();
        true
    }

    pub fn close(&mut self) {
        self.closed = true;
        self.phones.clear();
        self.retiring.clear();
        for tx in self.clients.values() {
            let _ = tx.send(true);
        }
    }
}

/// Tear down every active session. Used during graceful shutdown so we
/// don't leak containers, audio processes, or GStreamer pipelines.
pub async fn stop_all_sessions(state: &AppState) {
    let sessions: HashMap<String, Arc<Session>> =
        { std::mem::take(&mut *state.sessions.lock().await) };
    for session in sessions.into_values() {
        cleanup_session(&session, state.runtime.as_deref()).await;
        log::info!("Game session stopped");
    }
}

/// Tear down a single session by id. No-op if the session is already gone.
pub async fn stop_session(state: &AppState, session_id: &str) -> bool {
    let session = { state.sessions.lock().await.remove(session_id) };
    if let Some(session) = session {
        let stopped = cleanup_session(&session, state.runtime.as_deref()).await;
        log::info!("Game session stopped");
        return stopped;
    }
    false
}

async fn cleanup_session(session: &Session, runtime: Option<&dyn Runtime>) -> bool {
    let mut stopped = session.container_name.is_none();
    if let Some(gate) = &session.setup {
        gate.revoke();
        drop(session.stream.gesture.lock().await);
    }
    session.twitch.lock().await.take();
    session.peers.lock().await.close();
    // R-M5: StreamSession::stop blocks (pipeline NULL + thread join, up to
    // ~3 s) — run it on a blocking worker so it never stalls a Tokio worker.
    {
        let stream = session.stream.clone();
        let _ = tokio::task::spawn_blocking(move || stream.stop()).await;
    }
    let save_lease = session.save_lease.lock().await.take();
    if let Some(ref name) = session.container_name {
        if let Some(runtime) = runtime {
            // Cleanup is best-effort across multiple subsystems; if the
            // runtime stop fails we still need to unload PulseAudio and
            // decrement metrics. Log so the failure isn't invisible.
            if let Err(e) = runtime
                .stop_game(name, &session.owner_sub, session.app_id.as_deref())
                .await
            {
                log::warn!("Failed to stop workload {} during cleanup: {:#}", name, e);
            } else {
                stopped = true;
                if let Some(lease) = save_lease {
                    lease.after_exit(session.media_id.as_deref()).await;
                }
            }
        }
    }
    if let Some(audio) = &session.audio {
        audio.stop().await;
    }
    if let Some(dir) = session.sockets.lock().await.take() {
        let _ = tokio::task::spawn_blocking(move || drop(dir)).await;
    }
    metrics::SESSIONS_ACTIVE.dec();
    metrics::SESSIONS_STOPPED_TOTAL.inc();
    stopped
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn handoff_holds_one_outgoing_transport_until_ready_or_failure() {
        let mut peers = Peers::default();
        let key = Some(uuid::Uuid::new_v4());
        let (old_id, old) = peers.enter_instance(false, key, false).unwrap();
        let (_, second) = peers.enter(true).unwrap();
        let (new_id, new) = peers.enter_instance(true, key, true).unwrap();
        assert_eq!(peers.len(), 2);
        assert!(peers.enter(true).is_none());
        assert!(!*old.borrow());
        peers.ready(new_id);
        assert!(*old.borrow());
        assert_eq!(peers.leave(old_id), None);
        assert!(!*new.borrow() && !*second.borrow());
        let (failed, _) = peers.enter_instance(true, key, true).unwrap();
        peers.leave(failed);
        assert!(*new.borrow());
        assert!(!*second.borrow());
        assert!(peers.retiring.is_empty());
    }

    #[test]
    fn network_switch_replaces_only_the_same_player() {
        let mut peers = Peers::default();
        let key = Some(uuid::Uuid::new_v4());
        let (old, disconnected) = peers.enter_instance(false, key, false).unwrap();
        let (_, other) = peers.enter(true).unwrap();
        assert!(peers
            .enter_instance(true, Some(uuid::Uuid::new_v4()), false)
            .is_none());
        let (_, current) = peers.enter_instance(false, key, false).unwrap();
        assert!(*disconnected.borrow());
        assert!(!*other.borrow() && !*current.borrow());
        assert_eq!(peers.leave(old), None);
        assert_eq!(peers.len(), 2);
    }

    #[test]
    fn parked_countdown_includes_the_host_even_without_a_peer_limit() {
        let start = Instant::now();
        let now = start + Duration::from_secs(190);
        let mut clock = PlayClock::default();
        clock.park(start, None);
        let parked = clock.parking.unwrap();
        assert_eq!(parked.seconds(now, 200, 3600), (190, Some(3410)));
        assert_eq!(parked.seconds(now, 50, 3600), (190, Some(3550)));
        assert_eq!(parked.seconds(now, 200, 120), (190, Some(0)));
        assert_eq!(parked.seconds(now, 50, 0), (190, None));
        clock.park(start, Some(600));
        let limited = clock.parking.unwrap();
        assert_eq!(limited.seconds(now, 200, 300), (190, Some(110)));
        assert_eq!(limited.seconds(now, 200, 3600), (190, Some(410)));
    }

    #[test]
    fn parking_uses_the_teardown_deadline_and_resets_on_rejoin() {
        let mut peers = Peers::default();
        assert!(peers.clock.parking.is_none());
        let (owner, _) = peers.enter(false).unwrap();
        let generation = peers.leave(owner).unwrap();
        let now = Instant::now();
        let deadline = peers.clock.park(now, Some(1200)).unwrap();
        let parked = peers.clock.parking.unwrap();
        assert_eq!(
            parked.seconds(now + Duration::from_secs(480), 481, 3600),
            (480, Some(720))
        );
        assert_eq!(
            parked.seconds(deadline + Duration::from_secs(2), 3, 0),
            (1202, Some(0))
        );
        peers.enter(false).unwrap();
        assert!(peers.clock.parking.is_none());
        assert!(!peers.expire(generation));
    }

    #[test]
    fn play_time_counts_concurrent_viewers_once_and_freezes_without_a_viewer() {
        let mut clock = PlayClock::default();
        let start = Instant::now();
        let at = |s| start + Duration::from_secs(s);
        assert!(clock.played_at(at(30)).is_zero());
        clock.connect(at(30));
        clock.connect(at(50));
        assert_eq!(clock.played_at(at(95)).as_secs(), 65);
        assert_eq!(clock.park(at(100), None), None);
        assert_eq!(clock.parking.unwrap().seconds(at(800), 700, 0), (700, None));
        assert_eq!(clock.played_at(at(800)).as_secs(), 70);
        clock.connect(at(800));
        assert_eq!(clock.played_at(at(820)).as_secs(), 90);
    }

    #[test]
    fn guest_keeps_a_game_live_without_using_an_owner_slot() {
        let mut peers = Peers::default();
        let (owner, _) = peers.enter(false).unwrap();
        let (guest, _) = peers.enter(true).unwrap();
        peers.guests.insert(guest);
        assert!(peers.leave(owner).is_none());
        assert_eq!(peers.owner_count(), 0);
        assert!(!peers.is_parked());
        assert!(!peers.close_if_unchanged(Some(true)));
        let grace = peers.leave(guest).unwrap();
        assert!(peers.is_parked());
        assert!(!peers.close_if_unchanged(Some(false)));
        let (pc, _) = peers.enter(true).unwrap();
        assert!(!peers.expire(grace));
        assert!(!peers.close_if_unchanged(Some(true)));
        peers.leave(pc);
        assert!(peers.close_if_unchanged(Some(true)));
        assert!(peers.enter(true).is_none());
    }

    #[test]
    fn takeover_is_deferred_and_old_grace_cannot_stop_a_new_client() {
        let mut peers = Peers::default();
        let (pc, old) = peers.enter(false).unwrap();
        assert!(peers.enter(false).is_none());
        let (phone, new) = peers.enter(true).unwrap();
        assert!(!*old.borrow());
        assert!(peers.enter(true).is_none());
        peers.takeover(phone);
        assert!(*old.borrow() && !*new.borrow());
        assert_eq!(peers.leave(pc), None);
        let grace = peers.leave(phone).unwrap();
        let (next, _) = peers.enter(false).unwrap();
        assert!(!peers.expire(grace));
        let current = peers.leave(next).unwrap();
        assert!(!peers.expire(grace));
        assert!(peers.expire(current));
        assert!(peers.enter(true).is_none());
    }
}

#[test]
fn reservations_cover_launches_in_progress_and_release_on_cancel() {
    let launching = Launches::default();
    let mut limits = crate::config::runner::test_config();
    limits.max_sessions_per_user = 1;
    limits.max_sessions_global = 2;
    let first = launching
        .reserve("a", Some("1"), "first", (0, 0), &limits)
        .unwrap();
    assert!(launching
        .reserve("a", None, "second", (0, 0), &limits)
        .is_err());
    let second = launching
        .reserve("b", Some("1"), "first", (0, 0), &limits)
        .unwrap();
    assert!(launching
        .reserve("c", None, "title", (0, 0), &limits)
        .is_err());
    drop(second);
    assert!(launching
        .reserve("c", None, "title", (1, 0), &limits)
        .is_err());
    limits.max_sessions_per_user = 0;
    assert!(launching
        .reserve("a", Some("1"), "renamed", (0, 0), &limits)
        .is_err());
    drop(first);
    assert!(launching
        .reserve("a", Some("1"), "first", (1, 0), &limits)
        .is_ok());
}
