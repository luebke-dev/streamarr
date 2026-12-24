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
use std::collections::BTreeMap;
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
    Lend {
        member: Uuid,
    },
    Watch {
        member: Uuid,
    },
    Claim {
        member: Option<Uuid>,
    },
    Pass {
        member: Option<Uuid>,
        target: Option<Uuid>,
    },
    Unclaim {
        member: Uuid,
    },
    Renew {
        member: Uuid,
    },
    Release {
        member: Uuid,
    },
    Players,
    Close,
}

struct Viewer {
    ticket: Option<Uuid>,
    peer: Option<u64>,
    pad: Option<usize>,
    expires: Instant,
}

#[derive(Default)]
pub(super) struct Seats {
    room: Option<Uuid>,
    // Only the owner can explicitly lend pad zero to a paired couch display.
    display: Option<Uuid>,
    pads: usize,
    viewers: BTreeMap<Uuid, Viewer>,
}

impl Seats {
    fn open(&mut self, room: Uuid, pads: usize) -> Result<(), StatusCode> {
        if self.display.is_some()
            || !(1..=4).contains(&pads)
            || self.room.is_some_and(|id| id != room)
        {
            return Err(StatusCode::CONFLICT);
        }
        self.room = Some(room);
        self.pads = pads;
        Ok(())
    }

    fn lend(&mut self, room: Uuid, member: Uuid, pads: usize) -> Result<(), StatusCode> {
        if self.room.is_some() || pads != 1 {
            return Err(StatusCode::CONFLICT);
        }
        self.room = Some(room);
        self.display = Some(member);
        self.pads = 1;
        Ok(())
    }

    /// Tickets authorize viewing. A new viewer has no input route and does not
    /// consume a controller. A transport replacement keeps the same assignment.
    fn watch(&mut self, member: Uuid, now: Instant) -> Result<(Uuid, Option<usize>), StatusCode> {
        if self.display.is_some_and(|display| member != display) {
            return Err(StatusCode::FORBIDDEN);
        }
        let ticket = Uuid::new_v4();
        let viewer = self.viewers.entry(member).or_insert(Viewer {
            ticket: None,
            peer: None,
            pad: self.display.map(|_| 0),
            expires: now + LEASE,
        });
        viewer.ticket = Some(ticket);
        viewer.expires = now + LEASE;
        Ok((ticket, viewer.pad))
    }

    pub fn attach(
        &mut self,
        ticket: Uuid,
        peer: u64,
        now: Instant,
    ) -> Option<(Option<usize>, Option<u64>)> {
        let v = self
            .viewers
            .values_mut()
            .find(|v| v.ticket == Some(ticket) && v.expires > now)?;
        v.ticket = None;
        Some((v.pad, v.peer.replace(peer)))
    }

    /// Called while holding the session peer lock. The user cannot supply
    /// another player's number or reserve a controller before connecting.
    fn controller(
        &mut self,
        member: Option<Uuid>,
        take: bool,
        stream: &StreamSession,
    ) -> Result<Option<usize>, StatusCode> {
        if self.display.is_some() {
            return Err(StatusCode::FORBIDDEN);
        }
        if self.pads == 1 {
            let current = self.holder();
            if !take && current != member {
                return Ok(None);
            }
            let target = if take { member } else { None };
            if current != target {
                let next = if let Some(id) = target {
                    Some(
                        self.viewers
                            .get(&id)
                            .and_then(|v| v.peer)
                            .ok_or(StatusCode::CONFLICT)?,
                    )
                } else {
                    None
                };
                if let Some(id) = current {
                    let old = self.viewers.get_mut(&id).expect("existing holder");
                    old.pad = None;
                    // Guest-to-guest handoff clears the old holds and installs
                    // the new route under one input lock in enter_guest.
                    if let (None, Some(peer)) = (next, old.peer) {
                        stream.revoke_guest(peer);
                    }
                }
                if let (Some(id), Some(peer)) = (target, next) {
                    self.viewers.get_mut(&id).expect("connected viewer").pad = Some(0);
                    stream.assign_guest(peer, 0);
                }
            }
            return Ok(take.then_some(0));
        }
        let member = member.ok_or(StatusCode::FORBIDDEN)?;
        let free = (1..self.pads).find(|&p| !self.viewers.values().any(|v| v.pad == Some(p)));
        let v = self.viewers.get_mut(&member).ok_or(StatusCode::NOT_FOUND)?;
        let peer = v.peer.ok_or(StatusCode::CONFLICT)?;
        if take && v.pad.is_none() {
            let pad = free.ok_or(StatusCode::CONFLICT)?;
            stream.assign_guest(peer, pad);
            v.pad = Some(pad);
        } else if !take && v.pad.take().is_some() {
            // Release every held control before exposing the pad to another viewer.
            stream.revoke_guest(peer);
        }
        Ok(v.pad)
    }

    fn holder(&self) -> Option<Uuid> {
        self.viewers
            .iter()
            .find_map(|(&k, v)| (v.pad == Some(0)).then_some(k))
    }

    fn renew(&mut self, member: Uuid, now: Instant) -> Option<usize> {
        let v = self
            .viewers
            .get_mut(&member)
            .filter(|v| v.peer.is_some() && v.expires > now)?;
        v.expires = now + LEASE;
        v.pad
    }

    pub(super) fn local_display(&self, now: Instant) -> bool {
        self.room.is_none()
            || self
                .display
                .and_then(|member| self.viewers.get(&member))
                .is_some_and(|viewer| {
                    viewer.peer.is_some() && viewer.expires > now && viewer.pad == Some(0)
                })
    }

    pub fn active(&self, id: u64, now: Instant) -> bool {
        self.viewers
            .values()
            .any(|v| v.peer == Some(id) && v.expires > now)
    }

    pub fn leave(&mut self, id: u64) {
        self.viewers.retain(|_, v| {
            if v.peer == Some(id) {
                v.peer = None;
                return v.ticket.is_some();
            }
            true
        });
    }

    fn remove(&mut self, predicate: impl Fn(Uuid, &Viewer) -> bool) -> Vec<u64> {
        let mut removed = Vec::new();
        self.viewers.retain(|&member, viewer| {
            if !predicate(member, viewer) {
                return true;
            }
            removed.extend(viewer.peer);
            false
        });
        removed
    }
}

pub(super) async fn handle(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(command): Json<Command>,
) -> Result<Json<Value>, StatusCode> {
    let session = state.owned_session(&headers, &id, "party").await?;
    if let Action::Watch { member } | Action::Lend { member } = &command.action {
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
    if matches!(action, Action::Open | Action::Lend { .. }) {
        let count = stream.pad_count();
        if let Action::Lend { member } = action {
            peers.seats.lend(room, member, count)?;
        } else {
            peers.seats.open(room, count)?;
        }
        peers.phones.clear();
        peers.shared = true;
        stream.set_party(true);
        return Ok(json!({"controllers": count}));
    }
    if peers.seats.room != Some(room) {
        return Err(StatusCode::NOT_FOUND);
    }
    let now = Instant::now();
    for id in peers.seats.remove(|_, s| s.expires <= now) {
        peers.revoke_guest(stream, id);
    }
    let removed = match action {
        Action::Watch { member } => {
            let (ticket, pad) = peers.seats.watch(member, now)?;
            return Ok(json!({"ticket_id":ticket,"controller":pad.map_or(0, |p| p + 1)}));
        }
        Action::Claim { member } => {
            let pad = peers.seats.controller(member, true, stream)?;
            return Ok(json!({"controller":pad.map(|p| p+1)}));
        }
        Action::Pass { member, target } => {
            if peers.seats.pads != 1 || peers.seats.holder() != member {
                return Err(StatusCode::CONFLICT);
            }
            peers.seats.controller(target, true, stream)?;
            return Ok(json!({}));
        }
        Action::Unclaim { member } => {
            peers.seats.controller(Some(member), false, stream)?;
            return Ok(json!({"controller": null}));
        }
        Action::Renew { member } => {
            let pad = peers.seats.renew(member, now);
            return Ok(json!({"controller":pad.map(|p| p + 1)}));
        }
        Action::Players => {
            let players: BTreeMap<_, _> = peers
                .seats
                .viewers
                .iter()
                .filter_map(|(id, v)| Some((id, v.peer.and(v.pad)? + 1)))
                .collect();
            let viewers: Vec<_> = peers
                .seats
                .viewers
                .iter()
                .filter_map(|(id, v)| v.peer.map(|_| id))
                .collect();
            return Ok(
                json!({"players":players, "controllers":peers.seats.pads, "viewers": viewers}),
            );
        }
        Action::Release { member } => peers.seats.remove(|id, _| id == member),
        Action::Close => {
            peers.phones.clear();
            peers.seats.room = None;
            peers.seats.display = None;
            stream.set_party(false);
            peers.seats.remove(|_, _| true)
        }
        Action::Open | Action::Lend { .. } => unreachable!(),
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
    fn only_a_paired_display_can_borrow_the_first_pad() {
        let mut seats = Seats::default();
        let now = Instant::now();
        let room = Uuid::new_v4();
        let display = Uuid::new_v4();
        for n in [0, 2, 3, 4] {
            assert!(seats.lend(room, display, n).is_err());
        }
        seats.lend(room, display, 1).unwrap();
        assert!(seats.open(room, 2).is_err());
        assert!(seats.watch(Uuid::new_v4(), now).is_err());
        assert!(!seats.local_display(now));
        let (ticket, pad) = seats.watch(display, now).unwrap();
        assert_eq!(pad, Some(0));
        assert_eq!(seats.attach(ticket, 1, now), Some((Some(0), None)));
        assert_eq!(seats.attach(ticket, 2, now), None);
        assert_eq!(seats.renew(display, now), Some(0));
        assert!(seats.local_display(now));
        assert!(!seats.local_display(now + LEASE));
        assert!(!seats.active(1, now + LEASE));
        seats.leave(1);
        assert!(seats.watch(Uuid::new_v4(), now).is_err());
    }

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
        assert_eq!(command(&mut peers, "watch"), Err(StatusCode::NOT_FOUND));
        assert_eq!(command(&mut peers, "open").unwrap()["controllers"], 4);
        assert!(peers.shared && stream.party_active());
        let watch = |peers: &mut Peers| {
            let value = command(peers, "watch").unwrap();

            serde_json::from_value::<Uuid>(value["ticket_id"].clone()).unwrap()
        };
        let ticket = watch(&mut peers);
        assert_eq!(
            command(&mut peers, "players").unwrap()["players"],
            json!({})
        );
        let (id, detached, pad) = peers.enter_guest(ticket, &stream).unwrap();
        assert_eq!(pad, None);
        assert!(stream.guest_pad(id).is_none());
        assert_eq!(
            command(&mut peers, "renew").unwrap()["controller"],
            Value::Null
        );
        assert_eq!(command(&mut peers, "claim").unwrap()["controller"], 2);
        assert_eq!(stream.guest_pad(id), Some(1));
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
        let fresh = watch(&mut peers);
        let (replacement, disconnect, index) = peers.enter_guest(fresh, &stream).unwrap();
        assert_eq!(index, Some(1));
        assert!(*detached.borrow());
        assert!(peers.leave(id).is_none());
        assert!(peers.seats.active(replacement, Instant::now()));
        command(&mut peers, "release").unwrap();
        assert!(*disconnect.borrow());
        assert!(!peers.seats.active(replacement, Instant::now()));
        let last = watch(&mut peers);
        command(&mut peers, "close").unwrap();
        assert!(peers.enter_guest(last, &stream).is_none());
        assert!(!stream.party_active());
        assert!(!*owner_exit.borrow());
        assert!(peers.leave(replacement).is_none());
        assert!(peers.leave(owner).is_some());
    }

    #[test]
    fn viewers_outnumber_controllers_and_never_steal_multiplayer_slots() {
        let mut seats = Seats::default();
        let now = Instant::now();
        let room = Uuid::new_v4();
        let stream = StreamSession::new(
            "/tmp/coordinator-test".into(),
            "/dev/null".into(),
            640,
            480,
            60,
        )
        .unwrap();
        stream.set_party(true);
        assert!(seats.open(room, 0).is_err());
        seats.open(room, 4).unwrap();
        assert!(seats.open(Uuid::new_v4(), 4).is_err());
        let members = [
            Uuid::new_v4(),
            Uuid::new_v4(),
            Uuid::new_v4(),
            Uuid::new_v4(),
        ];
        for (i, &member) in members.iter().enumerate() {
            let (ticket, pad) = seats.watch(member, now).unwrap();
            assert!(seats.controller(Some(member), true, &stream).is_err());
            assert_eq!(pad, None);
            assert_eq!(seats.attach(ticket, i as u64 + 10, now), Some((None, None)));
            assert!(seats.attach(ticket, 100, now).is_none());
        }
        for (i, &member) in members[..3].iter().enumerate() {
            assert_eq!(
                seats.controller(Some(member), true, &stream),
                Ok(Some(i + 1))
            );
        }
        assert_eq!(
            seats.controller(Some(members[3]), true, &stream),
            Err(StatusCode::CONFLICT)
        );
        assert_eq!(
            seats.controller(Some(members[1]), true, &stream),
            Ok(Some(2))
        );
        assert_eq!(seats.controller(Some(members[1]), false, &stream), Ok(None));
        assert_eq!(stream.guest_pad(11), None);
        assert!(seats.active(11, now));
        assert_eq!(
            seats.controller(Some(members[3]), true, &stream),
            Ok(Some(2))
        );
        assert_eq!(stream.guest_pad(13), Some(2));
        let (key, pad) = seats.watch(members[3], now).unwrap();
        assert_eq!(pad, Some(2));
        assert_eq!(seats.attach(key, 99, now), Some((Some(2), Some(13))));
        seats.leave(13);
        assert!(seats.active(99, now));
        assert_eq!(seats.remove(|id, _| id == members[3]), vec![99]);
    }

    #[test]
    fn single_controller_takeover_requires_an_attached_viewer_and_can_return_to_owner() {
        let mut seats = Seats::default();
        let now = Instant::now();
        seats.open(Uuid::new_v4(), 1).unwrap();
        let stream = StreamSession::new(
            "/tmp/coordinator-test".into(),
            "/dev/null".into(),
            640,
            480,
            60,
        )
        .unwrap();
        stream.set_party(true);
        let a = Uuid::new_v4();
        let b = Uuid::new_v4();
        for (peer, user) in [(7, a), (8, b)] {
            let (ticket, n) = seats.watch(user, now).unwrap();
            assert_eq!(n, None);
            seats.attach(ticket, peer, now).unwrap();
        }
        assert!(seats.holder().is_none());
        seats.controller(Some(a), true, &stream).unwrap();
        assert_eq!(stream.guest_pad(7), Some(0));
        assert!(seats
            .controller(Some(Uuid::new_v4()), true, &stream)
            .is_err());
        assert_eq!(stream.guest_pad(7), Some(0));
        seats.controller(Some(b), true, &stream).unwrap();
        assert_eq!(stream.guest_pad(7), None);
        assert_eq!(stream.guest_pad(8), Some(0));
        seats.controller(Some(a), false, &stream).unwrap();
        assert_eq!(seats.holder(), Some(b));
        seats.controller(None, true, &stream).unwrap();
        assert_eq!(stream.guest_pad(8), None);
        assert_eq!(seats.holder(), None);
        assert!(seats.active(8, now));
    }

    #[test]
    fn expired_and_unused_reservations_cannot_be_kept_alive() {
        let mut seats = Seats::default();
        let now = Instant::now();
        seats.open(Uuid::new_v4(), 2).unwrap();
        let member = Uuid::new_v4();
        let (key, _) = seats.watch(member, now).unwrap();
        assert!(seats.renew(member, now).is_none());
        assert_eq!(seats.attach(key, 1, now), Some((None, None)));
        assert_eq!(seats.renew(member, now + Duration::from_secs(10)), None);
        assert!(seats.active(1, now + LEASE));
        let expired = now + LEASE + Duration::from_secs(11);
        assert!(!seats.active(1, expired));
        assert!(seats.renew(member, expired).is_none());
        seats.leave(1);
        let (key, _) = seats.watch(member, now).unwrap();
        assert!(seats.attach(key, 2, expired).is_none());
    }
}
