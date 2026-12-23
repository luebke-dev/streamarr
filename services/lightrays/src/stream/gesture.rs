//! Short authenticated controller gestures on the root session's existing input route.
use super::{dispatch, StreamSession};
use crate::server::{auth, state::AppState};
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    Json,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{sync::Arc, time::Duration};

// Player IDs start at 1. This route never takes a client slot or takeover lease.
const GESTURE: u64 = 0;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Command {
    buttons: Vec<u8>,
    sticks: [f64; 4],
    duration_ms: u16,
}

impl Command {
    fn events(&self) -> Result<Vec<Value>, StatusCode> {
        if !(50..=300).contains(&self.duration_ms)
            || self.buttons.len() > 4
            || self.sticks.iter().any(|v| !(-1.0..=1.0).contains(v))
        {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        let mut events = Vec::new();
        for (i, &index) in self.buttons.iter().enumerate() {
            if index > 16
                || self.buttons[..i].contains(&index)
                || (12..=15).contains(&index) && self.buttons.contains(&(index ^ 1))
            {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            events.push(json!({"type":"gamepadbutton","index":index,"pressed":true}));
        }
        for (i, &value) in self.sticks.iter().enumerate() {
            if value != 0. {
                events.push(json!({"type":"gamepadaxis","stick":i/2,"axis":i%2,"value":value}));
            }
        }
        if events.is_empty() {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        Ok(events)
    }
}

// Drop also runs when the HTTP client cancels. Release through the same
// per-peer arbitration that preserves other players' held buttons and axes.
struct Held<'a> {
    stream: &'a StreamSession,
    events: Vec<Value>,
}

impl Drop for Held<'_> {
    fn drop(&mut self) {
        let mut routes = self.stream.routes.lock();
        for event in self.events.iter_mut().rev() {
            if event["type"] == "gamepadbutton" {
                event["pressed"] = false.into();
            } else {
                event["value"] = 0.into();
            }
            routes.route(GESTURE, event, |v| dispatch(&self.stream.inner, v));
        }
        routes.leave(GESTURE, |v| dispatch(&self.stream.inner, v));
    }
}

fn press<'a>(
    stream: &'a StreamSession,
    command: &Command,
    events: Vec<Value>,
) -> Result<Held<'a>, StatusCode> {
    let mut routes = stream.routes.lock();
    {
        let mut inner = stream.inner.lock();
        if inner.virtual_pad.is_empty()
            && (inner.gamepad.is_none() || command.buttons.contains(&16))
        {
            return Err(StatusCode::CONFLICT);
        }
        if !inner.note_and_allow_input() {
            return Err(StatusCode::TOO_MANY_REQUESTS);
        }
    }
    routes.enter(GESTURE, false);
    for event in &events {
        routes.route(GESTURE, event, |v| dispatch(&stream.inner, v));
    }
    Ok(Held { stream, events })
}

pub(crate) async fn control(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(cmd): Json<Command>,
) -> Result<Json<Value>, StatusCode> {
    let principal = auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    )
    .map_err(|_| StatusCode::UNAUTHORIZED)?;
    if state.config.jwt_secret.is_empty() || !principal.has_scope(&format!("lightrays:input:{id}"))
    {
        return Err(StatusCode::FORBIDDEN);
    }
    let session = state
        .sessions
        .lock()
        .await
        .get(&id)
        .filter(|s| s.owner_sub == principal.subject)
        .cloned()
        .ok_or(StatusCode::NOT_FOUND)?;
    let events = cmd.events()?;
    let stream = &session.stream;
    let _slot = stream
        .gesture
        .try_lock()
        .map_err(|_| StatusCode::CONFLICT)?;
    if session.peers.lock().await.len() == 0 {
        return Err(StatusCode::CONFLICT);
    }
    let held = press(stream, &cmd, events)?;
    tokio::time::sleep(Duration::from_millis(cmd.duration_ms.into())).await;
    drop(held);
    Ok(Json(json!({"status":"released"})))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_short_bounded_gesture_is_accepted() {
        let mut c = Command {
            buttons: vec![6, 7, 14, 16],
            sticks: [0., -1., 0.5, 0.],
            duration_ms: 120,
        };
        let events = c.events().unwrap();
        assert_eq!(events.len(), 6);
        assert_eq!(events[3]["index"], 16);
        assert_eq!(
            events[5],
            json!({"type":"gamepadaxis","stick":1,"axis":0,"value":0.5})
        );
        for duration in [49, 301] {
            c.duration_ms = duration;
            assert!(c.events().is_err());
        }
        c.duration_ms = 50;
        for buttons in [
            vec![17],
            vec![1, 1],
            vec![12, 13],
            vec![15, 14],
            vec![0, 1, 2, 3, 4],
        ] {
            c.buttons = buttons;
            assert!(c.events().is_err());
        }
        c.buttons.clear();
        for value in [1.01, -2., 0., f64::NAN] {
            c.sticks = [0., value, 0., 0.];
            assert!(c.events().is_err());
        }
        assert!(serde_json::from_value::<Command>(
            json!({"buttons":[0],"sticks":[0,0,0,0],"duration_ms":50,"key":"KeyW"})
        )
        .is_err());
    }

    #[test]
    fn isolated_input_route_is_released_even_on_cancellation() {
        let stream = StreamSession::new(
            "/tmp/lightrays-test".into(),
            "/dev/null".into(),
            1280,
            720,
            60,
        )
        .unwrap();
        let c = Command {
            buttons: vec![0, 7],
            sticks: [1., 0., 0., 0.],
            duration_ms: 120,
        };
        assert!(press(&stream, &c, c.events().unwrap()).is_err());
        let receiver = std::net::UdpSocket::bind("127.0.0.1:0").unwrap();
        receiver
            .set_read_timeout(Some(Duration::from_secs(1)))
            .unwrap();
        stream.inner.lock().gamepad = Some(crate::input::gamepad::RemoteGamepad::for_receiver(
            &receiver,
        ));
        stream.routes.lock().enter(1, false);
        let held = press(&stream, &c, c.events().unwrap()).unwrap();
        assert!(stream.routes.lock().active(GESTURE));
        drop(held);
        assert!(!stream.routes.lock().active(GESTURE));
        assert!(stream.routes.lock().active(1));
        let mut packet = [0; 20];
        for _ in 0..6 {
            assert_eq!(receiver.recv(&mut packet).unwrap(), packet.len());
        }
    }
}
