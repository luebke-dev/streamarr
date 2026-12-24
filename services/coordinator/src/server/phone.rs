//! Only the couch host can turn a join request into a one-use gamepad slot.
//! Neither socket has video, clipboard, keyboard or session controls.
mod lobby;
use super::{
    auth,
    state::{AppState, Peers, Session},
};
use axum::{
    extract::{
        ws::{Message, WebSocket, WebSocketUpgrade},
        Path, State,
    },
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    Json,
};
use lobby::{Approval, Join, Lobby};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::{
    sync::watch,
    time::{timeout, timeout_at},
};
use uuid::Uuid;

const TTL: Duration = Duration::from_secs(20);
const TIMEOUT: Duration = Duration::from_secs(6);

#[derive(Deserialize)]
#[serde(tag = "action", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum Command {
    Status,
    Open,
    Close {
        lobby_id: Uuid,
    },
    Answer {
        lobby_id: Uuid,
        request_id: Uuid,
        approval: Option<Approval>,
    },
    Invite {
        player: usize,
    },
    Cancel {
        ticket_id: Uuid,
    },
    Disconnect {
        player: usize,
    },
}

struct Grant {
    ticket: Uuid,
    expires: Instant,
    connected: Option<watch::Sender<()>>,
}

#[derive(Default)]
pub(super) struct Phones {
    slots: [Option<Grant>; 4],
    lobby: Option<Lobby>,
}

impl Phones {
    pub fn clear(&mut self) {
        *self = Self::default();
    }

    fn change(&mut self, command: Command, pads: usize, now: Instant) -> Result<Value, StatusCode> {
        let pads = pads.min(self.slots.len());
        let index = |player: usize| {
            player
                .checked_sub(1)
                .filter(|i| *i < pads)
                .ok_or(StatusCode::BAD_REQUEST)
        };
        for slot in &mut self.slots {
            if slot
                .as_ref()
                .is_some_and(|g| g.expires <= now && g.connected.is_none())
            {
                *slot = None;
            }
        }
        if self.lobby.as_ref().is_some_and(|l| !l.accepts(l.id(), now)) {
            self.lobby = None;
        }
        match command {
            Command::Open => {
                let lobby = Lobby::new(now);
                let id = lobby.id();
                self.lobby = Some(lobby);
                return Ok(json!({"lobby_id":id,"expires_in":lobby::LIFETIME.as_secs()}));
            }
            Command::Close { lobby_id } => {
                if self.lobby.as_ref().is_some_and(|l| l.id() == lobby_id) {
                    self.lobby = None;
                }
                return Ok(json!({}));
            }
            Command::Answer {
                lobby_id,
                request_id,
                approval,
            } => {
                self.lobby
                    .as_mut()
                    .filter(|l| l.id() == lobby_id)
                    .ok_or(StatusCode::NOT_FOUND)?
                    .answer(request_id, approval)?;
                return Ok(json!({}));
            }
            Command::Status => (),
            Command::Invite { player } => {
                let slot = &mut self.slots[index(player)?];
                if slot.is_some() {
                    return Err(StatusCode::CONFLICT);
                }
                let ticket = Uuid::new_v4();
                *slot = Some(Grant {
                    ticket,
                    expires: now + TTL,
                    connected: None,
                });
                return Ok(json!({"ticket_id":ticket,"expires_in":TTL.as_secs()}));
            }
            // An undeliverable answer may only release its own reservation.
            Command::Cancel { ticket_id } => self.remove(ticket_id, true),
            Command::Disconnect { player } => self.slots[index(player)?] = None,
        }
        let connected: Vec<_> = self
            .slots
            .iter()
            .enumerate()
            .filter_map(|(i, value)| value.as_ref()?.connected.as_ref().map(|_| i + 1))
            .collect();
        let reserved: Vec<_> = self
            .slots
            .iter()
            .enumerate()
            .filter_map(|(i, value)| value.as_ref()?.connected.is_none().then_some(i + 1))
            .collect();
        let pending = self.lobby.as_mut().map(|l| l.list(now)).unwrap_or_default();
        Ok(
            json!({"controllers":pads,"connected":connected,"reserved":reserved,
             "lobby_id":self.lobby.as_ref().map(Lobby::id),"pending":pending}),
        )
    }

    fn remove(&mut self, ticket: Uuid, pending_only: bool) {
        for slot in &mut self.slots {
            if slot
                .as_ref()
                .is_some_and(|g| g.ticket == ticket && (!pending_only || g.connected.is_none()))
            {
                *slot = None;
            }
        }
    }

    fn claim(&mut self, ticket: Uuid, now: Instant) -> Option<(usize, watch::Receiver<()>)> {
        for (index, slot) in self.slots.iter_mut().enumerate() {
            if let Some(g) = slot {
                if g.ticket == ticket && g.expires > now && g.connected.is_none() {
                    let (tx, rx) = watch::channel(());
                    g.connected = Some(tx);
                    return Some((index, rx));
                }
            }
        }
        None
    }
}

fn available(peers: &Peers) -> bool {
    !peers.is_closed() && !peers.is_parked() && peers.seats.local_display(Instant::now())
}

pub(super) async fn control(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(command): Json<Command>,
) -> Result<Json<Value>, StatusCode> {
    let session = state.owned_session(&headers, &id, "controller").await?;
    let mut peers = session.peers.lock().await;
    if !session.couch || !available(&peers) {
        return Err(StatusCode::NOT_FOUND);
    }
    peers
        .phones
        .change(command, session.stream.pad_count(), Instant::now())
        .map(Json)
}

pub(super) async fn upgrade(
    ws: WebSocketUpgrade,
    Path(id): Path<String>,
    headers: HeaderMap,
    State(state): State<Arc<AppState>>,
) -> Result<Response, StatusCode> {
    let cfg = &state.config;
    let principal = auth::verify_ws_token(
        &headers,
        &cfg.jwt_secret,
        &cfg.jwt_audience,
        &format!("pad:{id}"),
    )
    .map_err(|(status, _)| status)?;
    let asking = principal.has_scope("coordinator:ask");
    if !principal.has_scope("coordinator:ws")
        || !(asking || principal.has_scope("coordinator:pad"))
        || principal.scopes.len() != 2
    {
        return Err(StatusCode::FORBIDDEN);
    }
    let ticket = Uuid::parse_str(&principal.subject).map_err(|_| StatusCode::FORBIDDEN)?;
    let session = state
        .sessions
        .lock()
        .await
        .get(&id)
        .filter(|s| s.couch)
        .cloned()
        .ok_or(StatusCode::NOT_FOUND)?;
    Ok(ws
        .protocols(["coordinator"])
        .max_message_size(256)
        .max_frame_size(256)
        .on_upgrade(move |socket| async move {
            if asking {
                wait_room(socket, session, ticket).await
            } else {
                run(socket, session, ticket).await
            }
        })
        .into_response())
}

async fn write(socket: &mut WebSocket, text: String) -> bool {
    matches!(
        timeout(Duration::from_secs(2), socket.send(Message::Text(text))).await,
        Ok(Ok(()))
    )
}

async fn wait_room(mut socket: WebSocket, session: Arc<Session>, ticket: Uuid) {
    let Ok(Some(Ok(Message::Text(raw)))) = timeout(TIMEOUT, socket.recv()).await else {
        return;
    };
    let Ok(join) = serde_json::from_str::<Join>(&raw) else {
        return;
    };
    let (pin, duration, answer) = {
        let mut peers = session.peers.lock().await;
        if !available(&peers) {
            return;
        }
        let now = Instant::now();
        let Some(pending) = peers
            .phones
            .lobby
            .as_mut()
            .filter(|l| l.accepts(ticket, now))
            .and_then(|l| l.request(join, now))
        else {
            return;
        };
        pending
    };
    if !write(&mut socket, json!({"pin":pin}).to_string()).await {
        return;
    }
    let message = tokio::select! {
        _=socket.recv()=>return,
        result=timeout(duration,answer)=>match result{
            Ok(Ok(Some(approval)))=>json!({"approved":approval}),
            Ok(Ok(None))=>json!({"denied":true}),
            _=>return,
        }
    };
    write(&mut socket, message.to_string()).await;
}

async fn run(mut socket: WebSocket, session: Arc<Session>, ticket: Uuid) {
    // Consume on a successful upgrade, under the same lock as revoke/park.
    let (id, player, mut revoked, input) = {
        let mut peers = session.peers.lock().await;
        if !available(&peers) {
            return;
        }
        let Some((player, revoked)) = peers.phones.claim(ticket, Instant::now()) else {
            return;
        };
        let id = peers.next_input_id();
        (id, player, revoked, session.stream.phone_input(id, player))
    };
    let ready = json!({"player":player+1, "media_id":session.media_id});
    if write(&mut socket, ready.to_string()).await {
        let mut deadline = tokio::time::Instant::now() + TIMEOUT;
        let mut window = Instant::now();
        let mut count = 0;
        loop {
            let frame = tokio::select! {
                biased;
                _ = revoked.changed() => break,
                frame = timeout_at(deadline, socket.recv()) => frame,
            };
            // A noisy or unresponsive client must not keep a pad pressed.
            if window.elapsed() >= Duration::from_secs(1) {
                window = Instant::now();
                count = 0;
            }
            count += 1;
            if count > 512 {
                break;
            }
            match frame {
                Ok(Some(Ok(Message::Text(text)))) if text == "ping" => {
                    if !available(&*session.peers.lock().await) {
                        break;
                    }
                    deadline = tokio::time::Instant::now() + TIMEOUT;
                    if !write(&mut socket, "pong".into()).await {
                        break;
                    }
                }
                Ok(Some(Ok(Message::Text(text)))) => input(&text),
                _ => break,
            }
        }
    }
    session.stream.revoke_guest(id);
    session.peers.lock().await.phones.remove(ticket, false);
}

#[cfg(test)]
mod tests {
    use super::*;
    fn invite(phones: &mut Phones, player: usize, now: Instant) -> Uuid {
        let data = phones.change(Command::Invite { player }, 4, now).unwrap();
        serde_json::from_value(data["ticket_id"].clone()).unwrap()
    }

    #[test]
    fn one_shot_and_expiration_are_per_pad() {
        let mut phones = Phones::default();
        let now = Instant::now();
        for player in [0, 3, 5] {
            assert_eq!(
                phones.change(Command::Invite { player }, 2, now),
                Err(StatusCode::BAD_REQUEST)
            );
        }
        let first = invite(&mut phones, 2, now);
        assert_eq!(
            phones.change(Command::Invite { player: 2 }, 4, now),
            Err(StatusCode::CONFLICT)
        );
        assert_eq!(
            phones.change(Command::Status, 4, now).unwrap()["reserved"],
            json!([2])
        );
        phones
            .change(Command::Cancel { ticket_id: first }, 4, now)
            .unwrap();
        let id = invite(&mut phones, 2, now);
        assert!(phones.claim(first, now).is_none());
        phones
            .change(Command::Cancel { ticket_id: first }, 4, now)
            .unwrap();
        let (index, rx) = phones.claim(id, now).unwrap();
        assert_eq!(index, 1);
        assert!(phones.claim(id, now).is_none());
        assert_eq!(
            phones.change(Command::Invite { player: 2 }, 4, now),
            Err(StatusCode::CONFLICT)
        );
        phones
            .change(Command::Cancel { ticket_id: id }, 4, now)
            .unwrap();
        assert!(rx.has_changed().is_ok());
        let stale = invite(&mut phones, 3, now);
        assert!(phones.claim(stale, now + TTL).is_none());
        assert_eq!(
            phones.change(Command::Status, 4, now + TTL).unwrap()["connected"],
            json!([2])
        );
        phones
            .change(Command::Disconnect { player: 2 }, 4, now)
            .unwrap();
        assert!(rx.has_changed().is_err());
        assert!(phones.claim(id, now).is_none());
        let fresh = invite(&mut phones, 2, now);
        phones.remove(id, false);
        assert!(phones.claim(fresh, now).is_some());
    }

    #[test]
    fn closing_an_old_dialog_cannot_replace_or_revoke_the_next_lobby() {
        let mut phones = Phones::default();
        let now = Instant::now();
        let first = phones.change(Command::Open, 4, now).unwrap();
        let old = serde_json::from_value(first["lobby_id"].clone()).unwrap();
        let (_, _, mut rx) = phones
            .lobby
            .as_mut()
            .unwrap()
            .request(
                Join {
                    name: "Test".into(),
                },
                now,
            )
            .unwrap();
        let second = phones.change(Command::Open, 4, now).unwrap();
        assert_ne!(first, second);
        assert!(matches!(
            rx.try_recv(),
            Err(tokio::sync::oneshot::error::TryRecvError::Closed)
        ));
        phones
            .change(Command::Close { lobby_id: old }, 4, now)
            .unwrap();
        assert_eq!(
            phones.change(Command::Status, 4, now).unwrap()["lobby_id"],
            second["lobby_id"]
        );
        assert!(phones
            .change(Command::Status, 4, now + lobby::LIFETIME)
            .unwrap()["lobby_id"]
            .is_null());
    }

    #[test]
    fn last_display_revokes_connected_and_pending_phones_without_extending_parking() {
        let mut peers = Peers::default();
        assert!(!available(&peers));
        let (screen, _viewer) = peers.enter(false).unwrap();
        assert!(available(&peers));
        let now = Instant::now();
        let id = invite(&mut peers.phones, 1, now);
        let pending = invite(&mut peers.phones, 4, now);
        let (_, rx) = peers.phones.claim(id, now).unwrap();
        let input = peers.next_input_id();
        assert_ne!(screen, input);
        assert_eq!(peers.len(), 1);
        let generation = peers.leave(screen).unwrap();
        assert!(peers.unattended(generation));
        assert!(rx.has_changed().is_err());
        assert!(peers.phones.claim(pending, now).is_none());
        assert!(!available(&peers));
    }
}
