//! Short authenticated gestures on the root session's existing input route.
use super::{dispatch, SessionInner, StreamSession};
use crate::input;
use crate::server::state::{AppState, Session};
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

pub(crate) trait Gesture {
    const SCOPE: &'static str;
    fn duration_ms(&self) -> u16;
    fn available(&self, inner: &SessionInner) -> bool;
    fn events(&self) -> Result<Vec<Value>, StatusCode>;
}

impl Gesture for Command {
    const SCOPE: &'static str = "input";

    fn duration_ms(&self) -> u16 {
        self.duration_ms
    }

    fn available(&self, inner: &SessionInner) -> bool {
        !inner.virtual_pad.is_empty() || (!inner.gamepads.is_empty() && !self.buttons.contains(&16))
    }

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

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct KeyboardMouse {
    #[serde(default)]
    keys: Vec<String>,
    mouse: Option<Mouse>,
    duration_ms: u16,
}

#[derive(Deserialize)]
#[serde(untagged, deny_unknown_fields)]
pub(crate) enum KeyboardRequest {
    Gesture(KeyboardMouse),
    Line { text: String },
}

#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Mouse {
    x: Option<f64>,
    y: Option<f64>,
    dx: i32,
    dy: i32,
    buttons: Vec<u8>,
    wheel_x: i32,
    wheel_y: i32,
}

impl Mouse {
    fn append(&self, events: &mut Vec<Value>) -> Result<(), StatusCode> {
        let start = events.len();
        if self.buttons.len() > 3
            || self.dx.unsigned_abs() > 2048
            || self.dy.unsigned_abs() > 2048
            || self.wheel_x.unsigned_abs() > 600
            || self.wheel_y.unsigned_abs() > 600
        {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        // Absolute positions target the original frame, independent of encoder size.
        match (self.x, self.y) {
            (Some(x), Some(y))
                if (0.0..=1.0).contains(&x)
                    && (0.0..=1.0).contains(&y)
                    && (self.dx, self.dy) == (0, 0) =>
            {
                events.push(json!({"type":"mouseabs","x":x,"y":y,"w":1,"h":1}));
            }
            (None, None) => {}
            _ => return Err(StatusCode::UNPROCESSABLE_ENTITY),
        }
        for (i, &button) in self.buttons.iter().enumerate() {
            if button > 4 || self.buttons[..i].contains(&button) {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            events.push(json!({"type":"mousebutton","button":button,"pressed":true}));
        }
        // Move after pressing for relative drags and held-button camera controls.
        if (self.dx, self.dy) != (0, 0) {
            events.push(json!({"type":"mousemove","dx":self.dx,"dy":self.dy}));
        }
        if (self.wheel_x, self.wheel_y) != (0, 0) {
            events.push(json!({"type":"wheel","dx":self.wheel_x,"dy":self.wheel_y}));
        }
        if events.len() == start {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        Ok(())
    }
}

fn keyboard_available(inner: &SessionInner) -> bool {
    inner
        .compositor
        .as_ref()
        .is_some_and(|c| c.element.is_some())
}

fn key_event(code: &str) -> Value {
    json!({"type":"key","code":code,"pressed":true})
}

impl Gesture for KeyboardMouse {
    const SCOPE: &'static str = "keyboard-mouse";

    fn duration_ms(&self) -> u16 {
        self.duration_ms
    }

    fn available(&self, inner: &SessionInner) -> bool {
        keyboard_available(inner)
    }

    fn events(&self) -> Result<Vec<Value>, StatusCode> {
        if !(50..=300).contains(&self.duration_ms)
            || self.keys.len() > 4
            || (self.keys.is_empty() && self.mouse.is_none())
        {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        let mut events = Vec::new();
        for (i, code) in self.keys.iter().enumerate() {
            if input::js_code_to_linux(code).is_none() || self.keys[..i].contains(code) {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            events.push(key_event(code));
        }
        if let Some(mouse) = &self.mouse {
            mouse.append(&mut events)?;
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
            if event.get("pressed").is_some() {
                event["pressed"] = false.into();
            } else if event["type"] == "gamepadaxis" {
                event["value"] = 0.into();
            } else {
                // Wheel and pointer movements are impulses. Never replay them on release.
                continue;
            }
            routes.route(GESTURE, event, |v| dispatch(&self.stream.inner, v));
        }
        routes.leave(GESTURE, |v| dispatch(&self.stream.inner, v));
    }
}

fn press<'a>(
    stream: &'a StreamSession,
    command: &impl Gesture,
    events: Vec<Value>,
) -> Result<Held<'a>, StatusCode> {
    press_events(stream, |inner| command.available(inner), events, false)
}

fn press_events(
    stream: &StreamSession,
    available: impl FnOnce(&SessionInner) -> bool,
    events: Vec<Value>,
    require_idle: bool,
) -> Result<Held<'_>, StatusCode> {
    let mut routes = stream.routes.lock();
    if require_idle && routes.keyboard_busy() {
        return Err(StatusCode::CONFLICT);
    }
    {
        if !available(&stream.inner.lock()) {
            return Err(StatusCode::CONFLICT);
        }
        if !stream.input_budget.lock().allow() {
            return Err(StatusCode::TOO_MANY_REQUESTS);
        }
        stream
            .input_activity
            .store(super::unix_secs_now(), std::sync::atomic::Ordering::Relaxed);
    }
    routes.enter(GESTURE, false);
    for event in &events {
        routes.route(GESTURE, event, |v| dispatch(&stream.inner, v));
    }
    Ok(Held { stream, events })
}

async fn input_permitted(session: &Session) -> bool {
    match session.setup.as_ref() {
        Some(grant) => grant.active(),
        None => session.peers.lock().await.len() > 0,
    }
}

async fn hold(session: &Session, duration: Duration) {
    if let Some(grant) = session.setup.as_ref() {
        tokio::select! {
            _=grant.ended()=>{},
            _=tokio::time::sleep(duration)=>{},
        }
    } else {
        tokio::time::sleep(duration).await;
    }
}

async fn reserve(session: &Session) -> Result<tokio::sync::MutexGuard<'_, ()>, StatusCode> {
    let slot = session
        .stream
        .gesture
        .try_lock()
        .map_err(|_| StatusCode::CONFLICT)?;
    if !input_permitted(session).await {
        return Err(StatusCode::CONFLICT);
    }
    Ok(slot)
}

pub(crate) async fn control<T: Gesture>(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(cmd): Json<T>,
) -> Result<Json<Value>, StatusCode> {
    let session = state.owned_session(&headers, &id, T::SCOPE).await?;
    let events = cmd.events()?;
    let stream = &session.stream;
    let _slot = reserve(&session).await?;
    let held = press(stream, &cmd, events)?;
    hold(&session, Duration::from_millis(cmd.duration_ms().into())).await;
    drop(held);
    Ok(Json(json!({"status":"released"})))
}

pub(crate) async fn keyboard(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(request): Json<KeyboardRequest>,
) -> Result<Json<Value>, StatusCode> {
    let text = match request {
        KeyboardRequest::Gesture(cmd) => {
            return control(State(state), Path(id), headers, Json(cmd)).await;
        }
        KeyboardRequest::Line { text } => text,
    };
    let session = state
        .owned_session(&headers, &id, KeyboardMouse::SCOPE)
        .await?;
    let _slot = reserve(&session).await?;
    let layout = session.keyboard_layout.clone();
    let strokes = tokio::task::spawn_blocking(move || input::text::strokes(&layout, &text))
        .await
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
    let characters = strokes.len();
    for (index, keys) in strokes.into_iter().enumerate() {
        if index != 0 {
            tokio::time::sleep(Duration::from_millis(8)).await;
        }
        if !input_permitted(&session).await {
            return Err(StatusCode::CONFLICT);
        }
        let held = press_character(&session.stream, &keys)?;
        hold(&session, Duration::from_millis(20)).await;
        drop(held);
    }
    Ok(Json(json!({"status":"typed", "characters": characters})))
}

fn press_character<'a>(stream: &'a StreamSession, keys: &[String]) -> Result<Held<'a>, StatusCode> {
    let events = keys.iter().map(|code| key_event(code)).collect();
    press_events(stream, keyboard_available, events, true)
}

#[cfg(test)]
pub(crate) fn probe(
    stream: &StreamSession,
    frames: Option<gstreamer_app::AppSink>,
) -> (
    gstreamer::Pad,
    gstreamer::Pad,
    std::sync::mpsc::Receiver<gstreamer::Structure>,
) {
    use gstreamer::{self as gst, prelude::*};
    // A real upstream event probe on a synthetic compositor. No host input.
    let element = gst::ElementFactory::make("identity").build().unwrap();
    let source = element.static_pad("src").unwrap();
    let sink = element.static_pad("sink").unwrap();
    let upstream = gst::Pad::builder(gst::PadDirection::Src).build();
    let downstream = gst::Pad::builder(gst::PadDirection::Sink).build();
    for pad in [&source, &sink, &upstream, &downstream] {
        pad.set_active(true).unwrap();
    }
    upstream.link(&sink).unwrap();
    source.link(&downstream).unwrap();
    let (tx, rx) = std::sync::mpsc::channel();
    upstream.add_probe(gst::PadProbeType::EVENT_UPSTREAM, move |_, info| {
        if let Some(s) = info.event().and_then(|e| e.structure()) {
            tx.send(s.to_owned()).unwrap();
        }
        gst::PadProbeReturn::Handled
    });
    stream.inner.lock().compositor = Some(super::Compositor {
        pipeline: gst::Pipeline::new(),
        element: Some(element),
        capsfilter: None,
        sink: frames,
        wayland_display: String::new(),
    });

    (upstream, downstream, rx)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_is_never_an_extra_key_action() {
        assert!(matches!(
            serde_json::from_value::<KeyboardRequest>(json!({"text":"/g moin"})).unwrap(),
            KeyboardRequest::Line { .. }
        ));
        assert!(matches!(
            serde_json::from_value::<KeyboardRequest>(json!({"keys":["Enter"],"duration_ms":120}))
                .unwrap(),
            KeyboardRequest::Gesture(_)
        ));
        for data in [
            json!({"text":"test","keys":["Enter"]}),
            json!({"text":"test","duration_ms":50}),
            json!({"text":"test","mouse":{"x":0.5}}),
            json!({"text":"test","submit":true}),
        ] {
            assert!(serde_json::from_value::<KeyboardRequest>(data).is_err());
        }
    }

    #[test]
    fn reject_invalid_keyboard_and_mouse_actions_before_dispatch() {
        for data in [
            json!({}),
            json!({"keys":["KeyA","KeyA"]}),
            json!({"keys":["KeyW","KeyS","KeyD","KeyA","KeyE"]}),
            json!({"keys":["KeyW","Unknown"]}),
            json!({"keys":["KeyW"],"mouse":{}}),
            json!({"mouse":{"x":0.5}}),
            json!({"mouse":{"x":0.1,"y":0.5,"dx":1}}),
            json!({"mouse":{"x":-0.1,"y":0.5}}),
            json!({"mouse":{"buttons":[0,0]}}),
            json!({"mouse":{"buttons":[5]}}),
            json!({"mouse":{"buttons":[0,1,2,3]}}),
            json!({"mouse":{"dx":-2147483648}}),
            json!({"mouse":{"wheel_y":601}}),
        ] {
            let mut data = data;
            data["duration_ms"] = 120.into();
            let cmd: KeyboardMouse = serde_json::from_value(data).unwrap();
            assert!(cmd.events().is_err());
        }
        for data in [
            json!({"keys":["KeyW"],"buttons":[0],"duration_ms":100}),
            json!({"mouse":{"type":"key"},"duration_ms":100}),
            json!({"keys":["KeyW"],"repeat":2,"duration_ms":100}),
        ] {
            assert!(serde_json::from_value::<KeyboardMouse>(data).is_err());
        }
        for duration_ms in [49, 301] {
            let cmd = KeyboardMouse {
                keys: vec!["KeyA".into()],
                mouse: None,
                duration_ms,
            };
            assert!(cmd.events().is_err());
        }
        assert_ne!(KeyboardMouse::SCOPE, Command::SCOPE);
    }

    #[test]
    fn keyboard_mouse_releases_the_chord_once_in_reverse_without_replaying_motion() {
        use gstreamer as gst;
        gst::init().unwrap();
        let stream = StreamSession::new(
            "/tmp/coordinator-test".into(),
            "/dev/null".into(),
            2560,
            1440,
            60,
        )
        .unwrap();
        let cmd: KeyboardMouse = serde_json::from_value(json!({
            "keys":["ShiftLeft","KeyW"],
            "mouse":{"x":0.25,"y":0.5,"buttons":[2],"wheel_y":100},
            "duration_ms":120
        }))
        .unwrap();
        assert!(press(&stream, &cmd, cmd.events().unwrap()).is_err());

        let (_up, _down, rx) = probe(&stream, None);
        let held = press(&stream, &cmd, cmd.events().unwrap()).unwrap();
        drop(held);
        let events: Vec<_> = rx.try_iter().collect();
        assert_eq!(
            events.iter().map(|s| s.name().as_str()).collect::<Vec<_>>(),
            [
                "KeyboardKey",
                "KeyboardKey",
                "MouseMoveAbsolute",
                "MouseButton",
                "MouseAxis",
                "MouseButton",
                "KeyboardKey",
                "KeyboardKey"
            ]
        );
        assert_eq!(events[2].get::<f64>("pointer_x").unwrap(), 640.);
        assert_eq!(events[2].get::<f64>("pointer_y").unwrap(), 720.);
        assert_eq!(events[3].get::<u32>("button").unwrap(), 0x111);
        assert_eq!(events[4].get::<f64>("y").unwrap(), -100.);
        for (down, up, field) in [(0, 7, "key"), (1, 6, "key"), (3, 5, "button")] {
            assert!(events[down].get::<bool>("pressed").unwrap());
            assert!(!events[up].get::<bool>("pressed").unwrap());
            assert_eq!(
                events[down].get::<u32>(field).unwrap(),
                events[up].get::<u32>(field).unwrap()
            );
        }
        let drag: KeyboardMouse = serde_json::from_value(json!({
            "mouse":{"buttons":[0],"dx":-110,"dy":9},"duration_ms":50
        }))
        .unwrap();
        drop(press(&stream, &drag, drag.events().unwrap()).unwrap());
        let drag_events: Vec<_> = rx.try_iter().collect();
        assert_eq!(drag_events.len(), 3);
        assert_eq!(drag_events[1].name(), "MouseMoveRelative");
        assert_eq!(drag_events[1].get::<f64>("pointer_x").unwrap(), -110.);
        assert!(!stream.routes.lock().active(GESTURE));

        // A live player's Ctrl must not turn text into a shortcut.
        let ctrl = json!({"type":"key","code":"ControlLeft","pressed":true});
        stream.routes.lock().enter(1, false);
        stream.routes.lock().route(1, &ctrl, |_| {});
        let strokes = input::text::strokes("de", "/g moin").unwrap();
        assert!(press_character(&stream, &strokes[0]).is_err());
        assert!(rx.try_recv().is_err());
        stream.routes.lock().leave(1, |_| {});
        for codes in strokes {
            drop(press_character(&stream, &codes).unwrap());
            assert!(!stream.routes.lock().keyboard_busy());
        }
        let line: Vec<_> = rx
            .try_iter()
            .map(|s| {
                (
                    s.get::<u32>("key").unwrap(),
                    s.get::<bool>("pressed").unwrap(),
                )
            })
            .collect();
        assert_eq!(
            line,
            [
                (42, true),
                (8, true),
                (8, false),
                (42, false),
                (34, true),
                (34, false),
                (57, true),
                (57, false),
                (50, true),
                (50, false),
                (24, true),
                (24, false),
                (23, true),
                (23, false),
                (49, true),
                (49, false),
            ]
        );
    }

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
            "/tmp/coordinator-test".into(),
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
        stream
            .inner
            .lock()
            .gamepads
            .push(crate::input::gamepad::RemoteGamepad::for_receiver(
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
