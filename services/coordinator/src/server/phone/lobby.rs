//! One QR admits requests, never inputs. Names are discarded when a request
//! is answered or its waiting socket goes away.
use axum::http::StatusCode;
use serde::Deserialize;
use serde_json::{json, Value};
use std::time::{Duration, Instant};
use tokio::sync::oneshot;
use uuid::Uuid;

pub(super) const LIFETIME: Duration = Duration::from_secs(300);
pub(super) const WAIT: Duration = Duration::from_secs(90);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Join {
    pub name: String,
}

#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
pub(in crate::server) struct Approval {
    session_id: String,
    ticket: String,
    seat: u8,
}

struct Request {
    id: Uuid,
    name: String,
    pin: String,
    answer: oneshot::Sender<Option<Approval>>,
}

pub(super) struct Lobby {
    id: Uuid,
    expires: Instant,
    pending: Vec<Request>,
}

impl Lobby {
    pub fn new(now: Instant) -> Self {
        Self {
            id: Uuid::new_v4(),
            expires: now + LIFETIME,
            pending: vec![],
        }
    }

    pub fn id(&self) -> Uuid {
        self.id
    }

    pub fn accepts(&self, id: Uuid, now: Instant) -> bool {
        self.id == id && self.expires > now
    }

    pub fn request(
        &mut self,
        join: Join,
        now: Instant,
    ) -> Option<(String, Duration, oneshot::Receiver<Option<Approval>>)> {
        self.pending.retain(|p| !p.answer.is_closed());
        let name = join.name.trim();
        if self.pending.len() >= 8
            || name.is_empty()
            || name.chars().count() > 32
            || name.chars().any(|c| {
                c.is_control() || matches!(c,'\u{202a}'..='\u{202e}'|'\u{2066}'..='\u{2069}')
            })
        {
            return None;
        }
        let wait = self.expires.checked_duration_since(now)?.min(WAIT);
        let id = Uuid::new_v4();
        let mut number = id.as_u128() % 10000;
        let mut pin = format!("{number:04}");
        while self.pending.iter().any(|p| p.pin == pin) {
            number = (number + 1) % 10000;
            pin = format!("{number:04}");
        }
        let (answer, rx) = oneshot::channel();
        self.pending.push(Request {
            id,
            name: name.into(),
            pin: pin.clone(),
            answer,
        });
        Some((pin, wait, rx))
    }

    pub fn list(&mut self, now: Instant) -> Vec<Value> {
        self.pending
            .retain(|p| self.expires > now && !p.answer.is_closed());
        self.pending
            .iter()
            .map(|p| json!({"id":p.id,"name":p.name,"pin":p.pin}))
            .collect()
    }

    pub fn answer(&mut self, request: Uuid, approval: Option<Approval>) -> Result<(), StatusCode> {
        let index = self
            .pending
            .iter()
            .position(|p| p.id == request)
            .ok_or(StatusCode::NOT_FOUND)?;
        self.pending
            .remove(index)
            .answer
            .send(approval)
            .map_err(|_| StatusCode::NOT_FOUND)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn guest(name: &str) -> Join {
        Join {
            name: name.to_string(),
        }
    }

    #[test]
    fn one_code_requires_separate_decisions_even_for_the_same_name() {
        let now = Instant::now();
        let mut lobby = Lobby::new(now);
        assert!(lobby.accepts(lobby.id(), now));
        assert!(!lobby.accepts(Uuid::new_v4(), now));
        assert!(!lobby.accepts(lobby.id(), now + LIFETIME));
        let (first, _, mut a) = lobby.request(guest("Sam"), now).unwrap();
        let (second, _, mut b) = lobby.request(guest("Sam"), now).unwrap();
        assert_ne!(first, second);
        let requests = lobby.list(now);
        assert_eq!(requests.len(), 2);
        let id = serde_json::from_value(requests[0]["id"].clone()).unwrap();
        assert!(a.try_recv().is_err());
        lobby
            .answer(
                id,
                Some(Approval {
                    ticket: "one".into(),
                    session_id: "slot".into(),
                    seat: 3,
                }),
            )
            .unwrap();
        assert_eq!(a.try_recv().unwrap().unwrap().seat, 3);
        assert!(lobby.answer(id, None).is_err());
        assert!(b.try_recv().is_err());
        lobby
            .answer(
                serde_json::from_value(requests[1]["id"].clone()).unwrap(),
                None,
            )
            .unwrap();
        assert!(b.try_recv().unwrap().is_none());
        assert!(lobby.list(now).is_empty());
    }

    #[test]
    fn bounded_volatile_waiting_list() {
        let now = Instant::now();
        let mut lobby = Lobby::new(now);
        for bad in [" ", "abc\ndef", "abc\u{202e}", &"a".repeat(33)] {
            assert!(lobby.request(guest(bad), now).is_none());
        }
        let mut sockets: Vec<_> = (0..8)
            .map(|_| lobby.request(guest("Player"), now).unwrap())
            .collect();
        assert!(lobby.request(guest("Player"), now).is_none());
        sockets.pop();
        assert_eq!(lobby.list(now).len(), 7);
        assert!(lobby.list(now + LIFETIME).is_empty());
        assert!(sockets
            .iter_mut()
            .all(|(_, _, rx)| matches!(rx.try_recv(), Err(oneshot::error::TryRecvError::Closed))));
    }
}
