use crate::input;
use serde_json::Value;
use std::collections::HashMap;

#[derive(Default)]
pub struct Inputs {
    devices: HashMap<u64, Device>,
    in_party: bool,
    lent_to: Option<u64>,
}

#[derive(Default)]
struct Device {
    // When present the peer owns only this gamepad. The number never comes
    // from an input packet, whether delivered by SCTP or WebSocket.
    guest_pad: Option<usize>,
    // A phone has no player transport or membership in the online party.
    phone: bool,
    pending: bool,
    axis_sequence: [[u64; 4]; 16],
    held: HashMap<Control, Value>,
}

#[derive(Hash, Eq, PartialEq)]
enum Control {
    Key(u32),
    Mouse(u32),
    Button(u64, u64),
    Trigger(u64, u64),
    Axis(u64, i64, i64),
}

fn control(v: &Value) -> Option<(Control, bool)> {
    let player = v["player"].as_u64().unwrap_or(0);
    if player > 15 {
        return None;
    }
    let pressed = v["pressed"].as_bool().unwrap_or(false);
    let moved = v["value"].as_f64().unwrap_or_default() != 0.;
    Some(match v["type"].as_str()? {
        "key" => (
            Control::Key(input::js_code_to_linux(v["code"].as_str()?)?),
            pressed,
        ),
        "mousebutton" => (
            Control::Mouse(input::browser_button_to_linux(
                v["button"].as_u64().unwrap_or(0) as u32,
            )),
            pressed,
        ),
        "gamepadbutton" => {
            let i = v["index"].as_u64()?;
            input::parse_gamepad_event(v, 0.)?;
            (Control::Button(player, i), pressed)
        }
        "gamepadtrigger" => {
            let i = v["index"].as_u64()?;
            if i > 1 || v["value"].as_u64()? > 255 {
                return None;
            }
            (Control::Trigger(player, i), moved)
        }
        "gamepadaxis" => {
            v["value"].as_f64()?;
            (
                Control::Axis(
                    player,
                    v["stick"].as_i64()?.clamp(0, 1),
                    v["axis"].as_i64()?.clamp(0, 1),
                ),
                moved,
            )
        }
        _ => return None,
    })
}

impl Inputs {
    /// Do not turn a line of text into shortcuts or disturb a held game key.
    pub(crate) fn keyboard_busy(&self) -> bool {
        self.devices
            .values()
            .any(|d| !d.pending && d.held.keys().any(|key| matches!(key, Control::Key(_))))
    }

    pub fn active(&self, id: u64) -> bool {
        self.lent_to.is_none() && self.devices.get(&id).is_some_and(|device| !device.pending)
    }

    // The physical Ctrl release may already have arrived during clipboard I/O.
    pub fn chord(&self, code: &str, mut send: impl FnMut(&Value)) {
        if self.lent_to.is_some() {
            return;
        }
        let held = |key: &str| {
            let key = Control::Key(input::js_code_to_linux(key).unwrap());
            self.devices
                .values()
                .any(|d| !d.pending && d.held.contains_key(&key))
        };
        if held(code) {
            return;
        }
        let ctrl = held("ControlLeft") || held("ControlRight");
        let mut key = |code: &str, pressed: bool| {
            send(&serde_json::json!({
                "type":"key", "code":code, "pressed":pressed
            }))
        };
        if !ctrl {
            key("ControlLeft", true);
        }
        key(code, true);
        key(code, false);
        if !ctrl {
            key("ControlLeft", false);
        }
    }

    pub fn enter(&mut self, id: u64, pending: bool) {
        self.devices.insert(
            id,
            Device {
                pending,
                ..Default::default()
            },
        );
    }

    pub fn party_active(&self) -> bool {
        self.in_party
    }

    pub fn set_party(&mut self, enabled: bool) {
        self.in_party = enabled;
    }

    pub fn guest_pad(&self, id: u64) -> Option<usize> {
        self.devices.get(&id)?.guest_pad
    }

    pub fn lent(&self) -> bool {
        self.lent_to.is_some()
    }

    pub fn enter_phone(&mut self, id: u64, player: usize) {
        self.devices.insert(
            id,
            Device {
                guest_pad: Some(player),
                phone: true,
                ..Default::default()
            },
        );
    }

    pub fn enter_guest(&mut self, id: u64, player: usize, mut send: impl FnMut(&Value)) {
        if player == 0 {
            // Drop old holds before handing P1 to another peer, including
            // pending transports. Owner devices stay attached as spectators.
            if let Some(previous) = self.lent_to {
                self.leave(previous, &mut send);
            }
            let owners: Vec<_> = self
                .devices
                .iter()
                .filter_map(|(id, d)| d.guest_pad.is_none().then_some((*id, d.pending)))
                .collect();
            for (owner, pending) in owners {
                self.leave(owner, &mut send);
                self.enter(owner, pending);
            }
            self.lent_to = Some(id);
        }
        self.devices.insert(
            id,
            Device {
                guest_pad: Some(player),
                ..Default::default()
            },
        );
    }

    /// Apply the authenticated player's slot before tracking any held input.
    pub fn route(&mut self, id: u64, v: &Value, send: impl FnOnce(&Value)) {
        let Some(device) = self.devices.get(&id) else {
            return;
        };
        let mut mapped;
        let v = if let Some(player) = device.guest_pad {
            if (!self.in_party && !device.phone)
                || player > 3
                || !v["type"].as_str().is_some_and(input::is_gamepad_message)
                || (v["type"] == "gamepadbutton" && v["index"].as_u64().is_none_or(|i| i > 15))
                || (v["type"] == "gamepadaxis"
                    && (!matches!(v["stick"].as_u64(), Some(0..=1))
                        || !matches!(v["axis"].as_u64(), Some(0..=1))
                        || !v["value"]
                            .as_f64()
                            .is_some_and(|x| (-1.0..=1.0).contains(&x))))
            {
                return;
            }
            mapped = v.clone();
            mapped["player"] = player.into();
            if control(&mapped).is_none() {
                return;
            }
            &mapped
        } else {
            if self.lent_to.is_some()
                || self.in_party && v["player"].as_u64().unwrap_or_default() != 0
            {
                return;
            }
            v
        };
        self.route_mapped(id, v, send);
    }

    fn route_mapped(&mut self, id: u64, v: &Value, send: impl FnOnce(&Value)) {
        let Some(device) = self.devices.get_mut(&id) else {
            return;
        };
        if let Some((key, held)) = control(v) {
            // Motion and reliable state updates can arrive out of order.
            if let (Control::Axis(player, stick, axis), Some(seq)) = (&key, v["seq"].as_u64()) {
                let latest =
                    &mut device.axis_sequence[*player as usize][(stick * 2 + axis) as usize];
                if seq <= *latest {
                    return;
                }
                *latest = seq;
            }
            if held {
                device.held.insert(key, v.clone());
            } else {
                device.held.remove(&key);
                if device.pending {
                    return;
                }
                if let Some(other) = self
                    .devices
                    .values()
                    .filter(|d| !d.pending)
                    .find_map(|d| d.held.get(&key))
                {
                    if matches!(key, Control::Axis(..) | Control::Trigger(..)) {
                        send(other)
                    }
                    return;
                }
                return send(v);
            }
        }
        if !device.pending {
            send(v)
        }
    }

    pub fn leave(&mut self, id: u64, mut send: impl FnMut(&Value)) {
        if self.lent_to == Some(id) {
            self.lent_to = None;
        }
        let Some(device) = self.devices.remove(&id) else {
            return;
        };
        if device.pending {
            return;
        }
        for (key, mut event) in device.held {
            if let Some(other) = self
                .devices
                .values()
                .filter(|d| !d.pending)
                .find_map(|d| d.held.get(&key))
            {
                if matches!(key, Control::Axis(..) | Control::Trigger(..)) {
                    send(other)
                }
                continue;
            }
            if matches!(key, Control::Axis(..) | Control::Trigger(..)) {
                event["value"] = 0.into()
            } else {
                event["pressed"] = false.into()
            }
            send(&event)
        }
    }

    pub fn takeover(&mut self, id: u64, mut send: impl FnMut(&Value)) {
        if !self.devices.get(&id).is_some_and(|d| d.pending) {
            return;
        }
        for old in self.devices.keys().copied().collect::<Vec<_>>() {
            if old != id && self.devices[&old].guest_pad.is_none() {
                self.leave(old, &mut send)
            }
        }
        let device = self.devices.get_mut(&id).unwrap();
        device.pending = false;
        for v in device.held.values() {
            send(v)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn phone_shares_only_the_granted_pad_and_releases_its_own_holds() {
        let mut routes = Inputs::default();
        routes.enter(1, false);
        routes.enter_phone(2, 1);
        let mut seen = Vec::new();
        for bad in [
            json!({"type":"key","code":"Enter","pressed":true}),
            json!({"type":"mousebutton","button":1,"pressed":true}),
            json!({"type":"gamepadbutton","index":16,"pressed":true}),
            json!({"type":"gamepadaxis","stick":0,"axis":1,"value":10}),
            json!({"type":"text","text":"test"}),
        ] {
            routes.route(2, &bad, |_| panic!("unexpected phone event"));
        }
        let button = json!({"type":"gamepadbutton","index":0,"pressed":true,"player":3});
        let stick = json!({"type":"gamepadaxis","stick":1,"axis":0,"value":0.5});
        routes.route(1, &button, |e| seen.push(e.clone()));
        routes.route(2, &button, |e| seen.push(e.clone()));
        routes.route(2, &stick, |e| seen.push(e.clone()));
        routes.leave(2, |e| seen.push(e.clone()));
        assert_eq!(seen.len(), 5);
        assert_eq!(seen[0]["player"], 3);
        assert!(seen[1..].iter().all(|e| e["player"] == 1));
        assert!(seen[3..].iter().any(|e| e["pressed"] == false));
        assert!(seen[3..].iter().any(|e| e["value"] == 0));
        routes.route(2, &button, |_| panic!("revoked phone"));
    }

    #[test]
    fn local_sticks_are_ordered_per_player() {
        let mut routes = Inputs::default();
        routes.enter(1, false);
        let mut seen = Vec::new();
        for (player, seq) in [(0, 3), (1, 2), (1, 1), (2, 1), (0, 2), (1, 3)] {
            let axis = json!({"type":"gamepadaxis","player":player,"seq":seq,"stick":0,"axis":1,"value":0.4});
            routes.route(1, &axis, |_| seen.push((player, seq)));
        }
        assert_eq!(seen, vec![(0, 3), (1, 2), (2, 1), (1, 3)]);
    }

    #[test]
    fn handing_over_player_one_releases_holds_and_mutes_owner_until_return() {
        let mut routes = Inputs::default();
        routes.set_party(true);
        routes.enter(100, false);
        let button = json!({"type":"gamepadbutton","index":0,"pressed":true});
        routes.route(100, &button, |_| {});
        let mut releases = Vec::new();
        routes.enter_guest(2, 0, |v| releases.push(v.clone()));
        assert_eq!(releases.len(), 1);
        assert_eq!(releases[0]["pressed"], false);
        for id in [100, 101] {
            if id == 101 {
                routes.enter(id, false);
            }
            routes.route(id, &button, |_| panic!("owner still active"));
            routes.route(
                id,
                &json!({"type":"key","code":"KeyW","pressed":true}),
                |_| panic!("keyboard still active"),
            );
        }
        let mut sent = 0;
        routes.route(2, &button, |_| sent += 1);
        assert_eq!(sent, 1);
        routes.leave(2, |_| sent += 1);
        routes.route(100, &button, |_| sent += 1);
        assert_eq!(sent, 3);
    }

    #[test]
    fn a_lent_pad_cannot_inject_keyboard_or_change_players() {
        let mut inputs = Inputs::default();
        inputs.set_party(true);
        inputs.enter_guest(11, 0, |_| {});
        inputs.route(
            11,
            &json!({"type":"key","key":"Enter","pressed":true}),
            |_| panic!("keyboard"),
        );
        let mut sent = vec![];
        inputs.route(
            11,
            &json!({"type":"gamepadbutton","player":2,"index":1,"pressed":true}),
            |msg| sent.push(msg.clone()),
        );
        inputs.leave(11, |msg| sent.push(msg.clone()));
        assert_eq!(sent.len(), 2);
        assert!(sent.iter().all(|msg| msg["player"] == 0));
        assert_eq!(sent[1]["pressed"], false);
    }

    #[test]
    fn party_routes_only_valid_gamepad_controls_and_preserves_peers_on_takeover() {
        let mut inputs = Inputs::default();
        inputs.set_party(true);
        inputs.enter(1, false);
        inputs.enter_guest(2, 1, |_| {});
        inputs.enter_guest(3, 2, |_| {});
        let mut sent = vec![];
        for packet in [
            json!({"type":"key","code":"KeyX","pressed":true}),
            json!({"type":"mousebutton","button":0,"pressed":true}),
            json!({"type":"gamepadbutton","index":16,"pressed":true}),
            json!({"type":"gamepadbutton","index":0}),
            json!({"type":"gamepadtrigger","index":0,"value":256}),
            json!({"type":"gamepadaxis","stick":0,"axis":7,"value":0.2}),
            json!({"type":"gamepadaxis","stick":0,"axis":0,"value":1.5}),
            json!({"type":"clipboard","text":"ignored"}),
        ] {
            inputs.route(2, &packet, |_| panic!("unexpected guest event"));
        }
        let press = json!({"type":"gamepadbutton","index":0,"player":3,"pressed":true});
        inputs.route(1, &press, |_| panic!("owner targeting another player"));
        for id in [2, 3] {
            inputs.route(id, &press, |v| sent.push(v.clone()));
        }
        assert_eq!(sent[0]["player"], 1);
        assert_eq!(sent[1]["player"], 2);
        inputs.enter(4, true);
        inputs.takeover(4, |_| panic!("guest held button lost on host handoff"));
        let axis = |seq| json!({"type":"gamepadaxis","stick":1,"axis":0,"value":0.8,"seq":seq});
        inputs.route(2, &axis(5), |v| sent.push(v.clone()));
        inputs.route(2, &axis(4), |_| panic!("out of order"));
        assert_eq!(sent.len(), 3);
        inputs.leave(2, |v| sent.push(v.clone()));
        assert_eq!(sent.len(), 5);
        assert!(sent[3..].iter().all(|v| v["player"] == 1));
        assert!(sent[3..].iter().any(|v| v["pressed"] == false));
        assert!(sent[3..].iter().any(|v| v["value"] == 0));
        inputs.route(2, &press, |_| panic!("revoked seat"));
        assert!(inputs.active(3));
        inputs.set_party(false);
        inputs.route(3, &press, |_| panic!("closed room"));
    }

    #[test]
    fn clipboard_chord_respects_peer_lifetime_and_physical_ctrl() {
        let mut inputs = Inputs::default();
        inputs.enter(1, false);
        inputs.enter(2, true);
        assert!(inputs.active(1));
        assert!(!inputs.active(2));
        let mut out = vec![];
        inputs.chord("KeyV", |v| {
            out.push((v["code"].clone(), v["pressed"].clone()))
        });
        assert_eq!(
            json!(out),
            json!([
                ["ControlLeft", true],
                ["KeyV", true],
                ["KeyV", false],
                ["ControlLeft", false]
            ])
        );
        inputs.route(
            1,
            &json!({"type":"key","code":"ControlRight","pressed":true}),
            |_| {},
        );
        out.clear();
        inputs.chord("KeyC", |v| {
            out.push((v["code"].clone(), v["pressed"].clone()))
        });
        assert_eq!(json!(out), json!([["KeyC", true], ["KeyC", false]]));
        inputs.leave(1, |_| {});
        assert!(!inputs.active(1));
    }

    #[test]
    fn buffered_takeover_releases_old_controls_and_rejects_late_packets() {
        let mut i = Inputs::default();
        i.enter(1, false);
        i.enter(2, true);
        let key = json!({"type":"key","code":"KeyW","pressed":true});
        for v in [
            &key,
            &json!({"type":"mousebutton","button":0,"pressed":true}),
            &json!({"type":"gamepadaxis","stick":0,"axis":1,"value":0.8}),
            &json!({"type":"gamepadtrigger","index":1,"value":180}),
        ] {
            i.route(1, v, |_| {})
        }
        i.route(2, &key, |_| panic!());
        let mut out = vec![];
        i.takeover(2, |v| out.push(v.clone()));
        assert_eq!(out.pop(), Some(key.clone()));
        assert_eq!(out.len(), 4);
        assert!(out.iter().all(|v| v["pressed"] == false || v["value"] == 0));
        i.route(1, &key, |_| panic!());
        i.leave(1, |_| panic!());
    }

    #[test]
    fn guide_is_released_when_the_last_peer_leaves() {
        let mut inputs = Inputs::default();
        let press = serde_json::json!({"type":"gamepadbutton","index":16,"pressed":true});
        for id in [1, 2] {
            inputs.enter(id, false);
            inputs.route(id, &press, |_| {});
        }
        inputs.leave(1, |_| panic!("still held by the second player"));
        let mut released = Vec::new();
        inputs.leave(2, |v| released.push(v.clone()));
        assert_eq!(released.len(), 1);
        assert_eq!(released[0]["index"], 16);
        assert_eq!(released[0]["pressed"], false);
    }

    #[test]
    fn shared_key_lasts_until_last_holder_leaves() {
        let mut i = Inputs::default();
        for id in 1..=2 {
            i.enter(id, false);
            i.route(
                id,
                &json!({"type":"key","code":"KeyW","pressed":true}),
                |_| {},
            );
        }
        i.leave(1, |_| panic!());
        let mut released = false;
        i.leave(2, |v| released = v["pressed"] == false);
        assert!(released)
    }
}

#[test]
fn delayed_motion_cannot_undo_a_release() {
    let mut inputs = Inputs::default();
    inputs.enter(1, false);
    let mut sent = Vec::new();
    for (axis, seq, value) in [(0, 2, 1), (0, 4, 0), (0, 3, -1), (0, 4, 0), (1, 1, 1)] {
        let v =
            serde_json::json!({"type":"gamepadaxis","stick":0,"axis":axis,"seq":seq,"value":value});
        inputs.route(1, &v, |v| sent.push(v["value"].as_i64().unwrap()));
    }
    assert_eq!(sent, [1, 0, 1]);
}
