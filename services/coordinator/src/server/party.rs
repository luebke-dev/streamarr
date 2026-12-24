//! Controller reservations for one shared game. Only Streamarr can change
//! memberships. A client gets a single-use signaling ticket, never the owner's.
use super::state::{AppState, Peers};
use crate::stream::StreamSession;
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    Json,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::{Duration, Instant};
use uuid::Uuid;

// Renewed only after a fresh server-side membership and media access check.
const LEASE: Duration = Duration::from_secs(35);

#[derive(Deserialize)]
pub(super) struct Command {
    room: Uuid,
    #[serde(flatten)]
    action: Action,
}

#[derive(Deserialize)]
#[serde(tag = "action", rename_all = "snake_case")]
enum Action {
    Open,
    Grant { member: Uuid },
    Renew { member: Uuid },
    Release { member: Uuid },
    Players,
    Close,
}

struct Seat {
    member: Uuid,
    ticket: Option<Uuid>,
    peer: Option<u64>,
    expires: Instant,
}

#[derive(Default)]
pub(super) struct Seats {
    room: Option<Uuid>,
    // The host always keeps index zero. Guests get indices one through three.
    slots: Vec<Option<Seat>>,
}

impl Seats {
    fn open(&mut self, room: Uuid, pads: usize) -> Result<(), StatusCode> {
        if !(2..=4).contains(&pads) || self.room.is_some_and(|id| id != room) {
            return Err(StatusCode::CONFLICT);
        }
        if self.room.is_none() {
            self.room = Some(room);
            self.slots.resize_with(pads - 1, || None);
        }
        Ok(())
    }

    fn grant(&mut self, member: Uuid, now: Instant) -> Result<(Uuid, usize), StatusCode> {
        let index = self
            .slots
            .iter()
            .position(|slot| slot.as_ref().is_some_and(|seat| seat.member == member))
            .or_else(|| self.slots.iter().position(Option::is_none))
            .ok_or(StatusCode::CONFLICT)?;
        let ticket = Uuid::new_v4();
        let seat = self.slots[index].get_or_insert(Seat {
            member,
            ticket: None,
            peer: None,
            expires: now + LEASE,
        });
        seat.ticket = Some(ticket);
        seat.expires = now + LEASE;
        Ok((ticket, index + 1))
    }

    /// The pad number comes exclusively from this reservation. On reconnect
    /// replace the participant's own peer, never an arbitrary client instance.
    pub fn attach(
        &mut self,
        ticket: Uuid,
        peer: u64,
        now: Instant,
    ) -> Option<(usize, Option<u64>)> {
        self.slots.iter_mut().enumerate().find_map(|(i, slot)| {
            let seat = slot.as_mut()?;
            if seat.expires <= now || seat.ticket != Some(ticket) {
                return None;
            }
            seat.ticket = None;
            Some((i + 1, seat.peer.replace(peer)))
        })
    }

    fn renew(&mut self, member: Uuid, now: Instant) -> Option<usize> {
        let (index, slot) = self.slots.iter_mut().enumerate().find(|(_, slot)| {
            slot.as_ref()
                .is_some_and(|s| s.member == member && s.peer.is_some() && s.expires > now)
        })?;
        slot.as_mut()?.expires = now + LEASE;
        Some(index + 1)
    }

    pub fn active(&self, id: u64, now: Instant) -> bool {
        self.slots
            .iter()
            .flatten()
            .any(|s| s.peer == Some(id) && s.expires > now)
    }

    pub fn leave(&mut self, id: u64) {
        for slot in &mut self.slots {
            if let Some(seat) = slot {
                if seat.peer == Some(id) {
                    seat.peer = None;
                    if seat.ticket.is_none() {
                        *slot = None;
                    }
                }
            }
        }
    }

    fn remove(&mut self, predicate: impl Fn(&Seat) -> bool) -> Vec<u64> {
        self.slots
            .iter_mut()
            .filter_map(|slot| {
                if predicate(slot.as_ref()?) {
                    slot.take()?.peer
                } else {
                    None
                }
            })
            .collect()
    }
}

pub(super) async fn handle(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(command): Json<Command>,
) -> Result<Json<Value>, StatusCode> {
    let session = state.owned_session(&headers, &id, "party").await?;
    if let Action::Grant { member } = &command.action {
        if member.to_string() == session.owner_sub {
            return Err(StatusCode::FORBIDDEN);
        }
    }
    let mut peers = session.peers.lock().await;
    change(&mut peers, &session.stream, command).map(Json)
}

fn change(
    peers: &mut Peers,
    stream: &StreamSession,
    Command { room, action }: Command,
) -> Result<Value, StatusCode> {
    if peers.is_closed() {
        return Err(StatusCode::NOT_FOUND);
    }
    if matches!(action, Action::Open) {
        let count = stream.pad_count();
        peers.seats.open(room, count)?;
        peers.shared = true;
        stream.set_party(true);
        return Ok(json!({"controllers": count}));
    }
    if peers.seats.room != Some(room) {
        return Err(StatusCode::NOT_FOUND);
    }
    let now = Instant::now();
    for id in peers.seats.remove(|s| s.expires <= now) {
        peers.revoke_guest(stream, id);
    }
    let removed = match action {
        Action::Grant { member } => {
            let (ticket, pad) = peers.seats.grant(member, now)?;
            return Ok(json!({"ticket_id":ticket,"controller":pad + 1}));
        }
        Action::Renew { member } => {
            let pad = peers.seats.renew(member, now);
            return Ok(json!({"controller":pad.map(|p| p + 1)}));
        }
        Action::Players => {
            // A reservation does not become a player until signaling connects.
            let players: std::collections::BTreeMap<_, _> = peers
                .seats
                .slots
                .iter()
                .enumerate()
                .filter_map(|(i, slot)| {
                    let seat = slot.as_ref()?;
                    seat.peer.map(|_| (seat.member, i + 2))
                })
                .collect();
            return Ok(json!({"players":players, "controllers":peers.seats.slots.len()+1}));
        }
        Action::Release { member } => peers.seats.remove(|s| s.member == member),
        Action::Close => {
            peers.seats.room = None;
            stream.set_party(false);
            peers.seats.remove(|_| true)
        }
        Action::Open => unreachable!(),
    };
    for id in removed {
        peers.revoke_guest(stream, id);
    }
    Ok(json!({}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commands_control_only_their_own_room_and_pad() {
        let stream = StreamSession::new(
            "/tmp/coordinator-test".into(),
            "/dev/null".into(),
            640,
            480,
            60,
        )
        .unwrap();
        stream.configure_gamepad(Some("127.0.0.1"), 0.1, 4);
        let mut peers = Peers::default();
        let room = Uuid::new_v4();
        let member = Uuid::new_v4();
        let command = |peers: &mut Peers, action: &str| {
            change(
                peers,
                &stream,
                serde_json::from_value(json!({"room":room,"action":action,"member":member}))
                    .unwrap(),
            )
        };
        assert_eq!(command(&mut peers, "grant"), Err(StatusCode::NOT_FOUND));
        assert_eq!(command(&mut peers, "open").unwrap()["controllers"], 4);
        assert!(peers.shared && stream.party_active());
        let grant = |peers: &mut Peers| {
            let value = command(peers, "grant").unwrap();
            assert_eq!(value["controller"], 2);
            serde_json::from_value::<Uuid>(value["ticket_id"].clone()).unwrap()
        };
        let ticket = grant(&mut peers);
        assert_eq!(
            command(&mut peers, "players").unwrap()["players"],
            json!({})
        );
        let (id, detached, pad) = peers.enter_guest(ticket, &stream).unwrap();
        assert_eq!(pad, 1);
        assert!(peers.enter_guest(ticket, &stream).is_none());
        assert_eq!(command(&mut peers, "renew").unwrap()["controller"], 2);
        assert_eq!(
            command(&mut peers, "players").unwrap()["players"][member.to_string()],
            2
        );
        let (owner, owner_exit) = peers.enter(false).unwrap();
        assert_eq!(peers.owner_count(), 1);
        assert_eq!(
            change(
                &mut peers,
                &stream,
                Command {
                    room: Uuid::new_v4(),
                    action: Action::Close
                }
            ),
            Err(StatusCode::NOT_FOUND)
        );
        assert!(!*detached.borrow());
        let fresh = grant(&mut peers);
        let (replacement, disconnect, index) = peers.enter_guest(fresh, &stream).unwrap();
        assert_eq!(index, 1);
        assert!(*detached.borrow());
        assert!(peers.leave(id).is_none());
        assert!(peers.seats.active(replacement, Instant::now()));
        command(&mut peers, "release").unwrap();
        assert!(*disconnect.borrow());
        assert!(!peers.seats.active(replacement, Instant::now()));
        let last = grant(&mut peers);
        command(&mut peers, "close").unwrap();
        assert!(peers.enter_guest(last, &stream).is_none());
        assert!(!stream.party_active());
        assert!(!*owner_exit.borrow());
        assert!(peers.leave(replacement).is_none());
        assert!(peers.leave(owner).is_some());
    }

    #[test]
    fn four_distinct_players_one_time_tickets_and_slot_reuse() {
        let mut seats = Seats::default();
        let now = Instant::now();
        let room = Uuid::new_v4();
        assert!(seats.open(room, 1).is_err());
        seats.open(room, 4).unwrap();
        assert!(seats.open(Uuid::new_v4(), 4).is_err());
        let members = [Uuid::new_v4(), Uuid::new_v4(), Uuid::new_v4()];
        for (i, &member) in members.iter().enumerate() {
            let (ticket, pad) = seats.grant(member, now).unwrap();
            assert_eq!(pad, i + 1);
            assert_eq!(seats.attach(ticket, i as u64 + 10, now), Some((pad, None)));
            assert!(seats.attach(ticket, 100, now).is_none());
        }
        assert!(seats.grant(Uuid::new_v4(), now).is_err());
        let (key, pad) = seats.grant(members[1], now).unwrap();
        assert_eq!(pad, 2);
        assert_eq!(seats.attach(key, 99, now), Some((2, Some(11))));
        seats.leave(11);
        assert!(seats.active(99, now));
        assert_eq!(seats.remove(|s| s.member == members[1]), vec![99]);
        assert!(!seats.active(99, now));
        assert_eq!(seats.grant(Uuid::new_v4(), now).unwrap().1, 2);
    }

    #[test]
    fn expired_and_unused_reservations_cannot_be_kept_alive() {
        let mut seats = Seats::default();
        let now = Instant::now();
        seats.open(Uuid::new_v4(), 2).unwrap();
        let member = Uuid::new_v4();
        let (key, _) = seats.grant(member, now).unwrap();
        assert!(seats.renew(member, now).is_none());
        assert_eq!(seats.attach(key, 1, now), Some((1, None)));
        assert_eq!(seats.renew(member, now + Duration::from_secs(10)), Some(1));
        assert!(seats.active(1, now + LEASE));
        let expired = now + LEASE + Duration::from_secs(11);
        assert!(!seats.active(1, expired));
        assert!(seats.renew(member, expired).is_none());
        seats.leave(1);
        let (key, _) = seats.grant(member, now).unwrap();
        assert!(seats.attach(key, 2, expired).is_none());
    }
}
