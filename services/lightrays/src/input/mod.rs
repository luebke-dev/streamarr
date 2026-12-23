//! Browser keycode → Linux scancode mapping and GStreamer input dispatch.

pub(crate) mod clipboard;
pub(crate) mod gamepad;
pub(crate) mod peers;
pub(crate) mod virtual_pad;

use gamepad::{GamepadEvent, RetroPadButton};

use gstreamer as gst;
use gstreamer::prelude::*;

// ─────────────────────────────────────────────────────────────────────────────
// Keycode mapping: JavaScript KeyboardEvent.code → Linux input scancode
// ─────────────────────────────────────────────────────────────────────────────

pub fn js_code_to_linux(code: &str) -> Option<u32> {
    match code {
        "Escape" => Some(1),
        "Digit1" => Some(2),
        "Digit2" => Some(3),
        "Digit3" => Some(4),
        "Digit4" => Some(5),
        "Digit5" => Some(6),
        "Digit6" => Some(7),
        "Digit7" => Some(8),
        "Digit8" => Some(9),
        "Digit9" => Some(10),
        "Digit0" => Some(11),
        "Minus" => Some(12),
        "Equal" => Some(13),
        "Backspace" => Some(14),
        "Tab" => Some(15),
        "KeyQ" => Some(16),
        "KeyW" => Some(17),
        "KeyE" => Some(18),
        "KeyR" => Some(19),
        "KeyT" => Some(20),
        "KeyY" => Some(21),
        "KeyU" => Some(22),
        "KeyI" => Some(23),
        "KeyO" => Some(24),
        "KeyP" => Some(25),
        "BracketLeft" => Some(26),
        "BracketRight" => Some(27),
        "Enter" => Some(28),
        "ControlLeft" => Some(29),
        "KeyA" => Some(30),
        "KeyS" => Some(31),
        "KeyD" => Some(32),
        "KeyF" => Some(33),
        "KeyG" => Some(34),
        "KeyH" => Some(35),
        "KeyJ" => Some(36),
        "KeyK" => Some(37),
        "KeyL" => Some(38),
        "Semicolon" => Some(39),
        "Quote" => Some(40),
        "Backquote" => Some(41),
        "ShiftLeft" => Some(42),
        "Backslash" => Some(43),
        "KeyZ" => Some(44),
        "KeyX" => Some(45),
        "KeyC" => Some(46),
        "KeyV" => Some(47),
        "KeyB" => Some(48),
        "KeyN" => Some(49),
        "KeyM" => Some(50),
        "Comma" => Some(51),
        "Period" => Some(52),
        "Slash" => Some(53),
        "ShiftRight" => Some(54),
        "NumpadMultiply" => Some(55),
        "AltLeft" => Some(56),
        "Space" => Some(57),
        "CapsLock" => Some(58),
        "F1" => Some(59),
        "F2" => Some(60),
        "F3" => Some(61),
        "F4" => Some(62),
        "F5" => Some(63),
        "F6" => Some(64),
        "F7" => Some(65),
        "F8" => Some(66),
        "F9" => Some(67),
        "F10" => Some(68),
        "NumLock" => Some(69),
        "ScrollLock" => Some(70),
        "Numpad7" => Some(71),
        "Numpad8" => Some(72),
        "Numpad9" => Some(73),
        "NumpadSubtract" => Some(74),
        "Numpad4" => Some(75),
        "Numpad5" => Some(76),
        "Numpad6" => Some(77),
        "NumpadAdd" => Some(78),
        "Numpad1" => Some(79),
        "Numpad2" => Some(80),
        "Numpad3" => Some(81),
        "Numpad0" => Some(82),
        "NumpadDecimal" => Some(83),
        "IntlBackslash" => Some(86),
        "F11" => Some(87),
        "F12" => Some(88),
        "NumpadEnter" => Some(96),
        "ControlRight" => Some(97),
        "NumpadDivide" => Some(98),
        "PrintScreen" => Some(99),
        "AltRight" => Some(100),
        "Home" => Some(102),
        "ArrowUp" => Some(103),
        "PageUp" => Some(104),
        "ArrowLeft" => Some(105),
        "ArrowRight" => Some(106),
        "End" => Some(107),
        "ArrowDown" => Some(108),
        "PageDown" => Some(109),
        "Insert" => Some(110),
        "Delete" => Some(111),
        "Pause" => Some(119),
        "MetaLeft" => Some(125),
        "MetaRight" => Some(126),
        "ContextMenu" => Some(127),
        _ => None,
    }
}

pub fn browser_button_to_linux(button: u32) -> u32 {
    match button {
        0 => 0x110, // BTN_LEFT
        1 => 0x112, // BTN_MIDDLE
        2 => 0x111, // BTN_RIGHT
        3 => 0x113, // BTN_SIDE
        4 => 0x114, // BTN_EXTRA
        _ => 0x110,
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Browser Gamepad API → RetroPad
// ─────────────────────────────────────────────────────────────────────────────

/// Map a browser `Gamepad.buttons` index to a RetroPad button.
///
/// Uses the W3C "standard gamepad" layout, which every modern browser
/// reports for a recognised pad (Xbox, DualShock/DualSense, 8BitDo, …):
///
/// | index | standard gamepad | RetroPad |
/// |-------|------------------|----------|
/// | 0     | bottom (A/✕)     | A        |
/// | 1     | right (B/○)      | B        |
/// | 2     | left (X/□)       | X        |
/// | 3     | top (Y/△)        | Y        |
/// | 4,5   | LB / RB          | L / R    |
/// | 6,7   | LT / RT          | L2 / R2  |
/// | 8     | Back/Select      | Select   |
/// | 9     | Start            | Start    |
/// | 10,11 | L3 / R3 (click)  | L3 / R3  |
/// | 12-15 | D-pad up/down/left/right | Up/Down/Left/Right |
/// | 16    | Guide/Home       | Virtual Xbox controller only |
///
/// Note the deliberate A/B and X/Y swap: a browser pads "A" is the *bottom*
/// face button, while RetroPad's B sits at bit 0 and A at bit 8. Nintendo
/// layouts label these the other way round, so a physical position maps to
/// the button a RetroPad game expects in that position.
pub fn browser_gamepad_button(index: u32) -> Option<RetroPadButton> {
    Some(match index {
        0 => RetroPadButton::A,
        1 => RetroPadButton::B,
        2 => RetroPadButton::X,
        3 => RetroPadButton::Y,
        4 => RetroPadButton::L,
        5 => RetroPadButton::R,
        6 => RetroPadButton::L2,
        7 => RetroPadButton::R2,
        8 => RetroPadButton::Select,
        9 => RetroPadButton::Start,
        10 => RetroPadButton::L3,
        11 => RetroPadButton::R3,
        12 => RetroPadButton::Up,
        13 => RetroPadButton::Down,
        14 => RetroPadButton::Left,
        15 => RetroPadButton::Right,
        // Guide/Home has no RetroPad equivalent. It has a dedicated event.
        _ => return None,
    })
}

// ─────────────────────────────────────────────────────────────────────────────
// Gamepad event parsing
// ─────────────────────────────────────────────────────────────────────────────

/// Both the WebRTC data channel and WebSocket fallback use these types.
pub fn is_gamepad_message(kind: &str) -> bool {
    matches!(kind, "gamepadbutton" | "gamepadaxis" | "gamepadtrigger")
}

/// Parse a gamepad message from the browser into a [`GamepadEvent`].
///
/// Two message shapes are accepted, mirroring the granular style of the
/// keyboard/mouse events so the browser can send only what changed:
///
/// ```json
/// {"type": "gamepadbutton", "index": 0, "pressed": true}
/// {"type": "gamepadaxis", "stick": 0, "axis": 1, "value": -0.75}
/// ```
///
/// `deadzone` is the user's analog-deadzone preference, applied to axes here
/// so the value that goes on the wire is already corrected. Returns `None`
/// for anything that is not a well-formed gamepad message.
pub fn parse_gamepad_event(data: &serde_json::Value, deadzone: f64) -> Option<GamepadEvent> {
    match data.get("type").and_then(|v| v.as_str())? {
        "gamepadbutton" => {
            let index = u32::try_from(data.get("index")?.as_u64()?).ok()?;
            let pressed = data.get("pressed").and_then(|v| v.as_bool())?;
            if index == 16 {
                return Some(GamepadEvent::Guide { pressed });
            }
            let button = browser_gamepad_button(index)?;
            Some(GamepadEvent::Button { button, pressed })
        }
        "gamepadaxis" => {
            let stick = data.get("stick").and_then(|v| v.as_i64())? as i32;
            let axis = data.get("axis").and_then(|v| v.as_i64())? as i32;
            let value = data.get("value").and_then(|v| v.as_f64())?;
            Some(GamepadEvent::Axis {
                stick: stick.clamp(0, 1),
                axis: axis.clamp(0, 1),
                value: gamepad::axis_to_i16(value, deadzone),
            })
        }
        _ => None,
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// GStreamer input dispatch
// ─────────────────────────────────────────────────────────────────────────────

fn send_gst_upstream(element: &gst::Element, structure: gst::Structure) -> bool {
    let event = gst::event::CustomUpstream::new(structure);
    element.send_event(event)
}

pub fn handle_input_json(
    compositor_element: &gst::Element,
    json_str: &str,
    screen_w: u32,
    screen_h: u32,
) {
    let data: serde_json::Value = match serde_json::from_str(json_str) {
        Ok(v) => v,
        Err(_) => return,
    };

    let msg_type = data.get("type").and_then(|v| v.as_str()).unwrap_or("");

    match msg_type {
        "key" => {
            let code = data.get("code").and_then(|v| v.as_str()).unwrap_or("");
            let pressed = data
                .get("pressed")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            if let Some(scancode) = js_code_to_linux(code) {
                let s = gst::Structure::builder("KeyboardKey")
                    .field("key", scancode)
                    .field("pressed", pressed)
                    .build();
                send_gst_upstream(compositor_element, s);
            }
        }
        "mousemove" => {
            let dx = data.get("dx").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let dy = data.get("dy").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let s = gst::Structure::builder("MouseMoveRelative")
                .field("pointer_x", dx)
                .field("pointer_y", dy)
                .build();
            send_gst_upstream(compositor_element, s);
        }
        "mouseabs" => {
            let x = data.get("x").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let y = data.get("y").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let client_w = data.get("w").and_then(|v| v.as_f64()).unwrap_or(1920.0);
            let client_h = data.get("h").and_then(|v| v.as_f64()).unwrap_or(1080.0);
            // Reject non-finite coordinates (NaN/inf) — a malicious client
            // could otherwise poison the compositor's pointer state (S-M5).
            if !x.is_finite() || !y.is_finite() || !client_w.is_finite() || !client_h.is_finite() {
                return;
            }
            let target_x = if client_w > 0.0 {
                x * (screen_w as f64 / client_w)
            } else {
                x
            };
            let target_y = if client_h > 0.0 {
                y * (screen_h as f64 / client_h)
            } else {
                y
            };
            // Clamp into the compositor's coordinate space.
            let target_x = target_x.clamp(0.0, screen_w as f64);
            let target_y = target_y.clamp(0.0, screen_h as f64);
            let s = gst::Structure::builder("MouseMoveAbsolute")
                .field("pointer_x", target_x)
                .field("pointer_y", target_y)
                .build();
            send_gst_upstream(compositor_element, s);
        }
        "mousebutton" => {
            let button = data.get("button").and_then(|v| v.as_u64()).unwrap_or(0) as u32;
            let pressed = data
                .get("pressed")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            let linux_btn = browser_button_to_linux(button);
            let s = gst::Structure::builder("MouseButton")
                .field("button", linux_btn)
                .field("pressed", pressed)
                .build();
            send_gst_upstream(compositor_element, s);
        }
        "wheel" => {
            let dx = data.get("dx").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let dy = data.get("dy").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let s = gst::Structure::builder("MouseAxis")
                .field("x", dx)
                .field("y", -dy) // Invert Y like browser convention
                .build();
            send_gst_upstream(compositor_element, s);
        }
        _ => {} // Unknown input type — silently ignore
    }
}

#[cfg(test)]
mod gamepad_tests {
    use super::*;

    #[test]
    fn gamepad_transport_includes_analog_pressure() {
        for kind in ["gamepadbutton", "gamepadaxis", "gamepadtrigger"] {
            assert!(is_gamepad_message(kind));
        }
        assert!(!is_gamepad_message("gamepad"));
        assert!(!is_gamepad_message("key"));
    }

    #[test]
    fn maps_standard_gamepad_layout_to_retropad() {
        assert_eq!(browser_gamepad_button(0), Some(RetroPadButton::A));
        assert_eq!(browser_gamepad_button(1), Some(RetroPadButton::B));
        assert_eq!(browser_gamepad_button(2), Some(RetroPadButton::X));
        assert_eq!(browser_gamepad_button(3), Some(RetroPadButton::Y));
        assert_eq!(browser_gamepad_button(4), Some(RetroPadButton::L));
        assert_eq!(browser_gamepad_button(5), Some(RetroPadButton::R));
        assert_eq!(browser_gamepad_button(8), Some(RetroPadButton::Select));
        assert_eq!(browser_gamepad_button(9), Some(RetroPadButton::Start));
        assert_eq!(browser_gamepad_button(12), Some(RetroPadButton::Up));
        assert_eq!(browser_gamepad_button(15), Some(RetroPadButton::Right));
    }

    #[test]
    fn guide_is_a_virtual_controller_button_only() {
        assert_eq!(browser_gamepad_button(16), None);
        for pressed in [true, false] {
            let event = serde_json::json!({"type":"gamepadbutton","index":16,"pressed":pressed});
            assert_eq!(
                parse_gamepad_event(&event, 0.),
                Some(GamepadEvent::Guide { pressed })
            );
        }
        for index in [17u64, 99, 1 << 32] {
            let event = serde_json::json!({"type":"gamepadbutton","index":index,"pressed":true});
            assert_eq!(parse_gamepad_event(&event, 0.), None);
        }
    }

    #[test]
    fn parses_button_press() {
        let v = serde_json::json!({"type":"gamepadbutton","index":9,"pressed":true});
        assert_eq!(
            parse_gamepad_event(&v, 0.0),
            Some(GamepadEvent::Button {
                button: RetroPadButton::Start,
                pressed: true,
            })
        );
    }

    #[test]
    fn parses_axis_with_deadzone_applied() {
        let v = serde_json::json!({"type":"gamepadaxis","stick":0,"axis":1,"value":-1.0});
        match parse_gamepad_event(&v, 0.15) {
            Some(GamepadEvent::Axis { stick, axis, value }) => {
                assert_eq!((stick, axis), (0, 1));
                assert_eq!(value, -i16::MAX);
            }
            other => panic!("expected axis event, got {other:?}"),
        }
    }

    #[test]
    fn malformed_gamepad_messages_are_rejected() {
        assert_eq!(parse_gamepad_event(&serde_json::json!({}), 0.0), None);
        assert_eq!(
            parse_gamepad_event(&serde_json::json!({"type":"gamepadbutton"}), 0.0),
            None
        );
        assert_eq!(
            parse_gamepad_event(
                &serde_json::json!({"type":"gamepadbutton","index":99,"pressed":true}),
                0.0
            ),
            None
        );
        // A keyboard message must not be mistaken for a gamepad one.
        assert_eq!(
            parse_gamepad_event(&serde_json::json!({"type":"key","code":"KeyA"}), 0.0),
            None
        );
    }

    #[test]
    fn out_of_range_stick_and_axis_are_clamped() {
        let v = serde_json::json!({"type":"gamepadaxis","stick":7,"axis":-3,"value":0.5});
        match parse_gamepad_event(&v, 0.0) {
            Some(GamepadEvent::Axis { stick, axis, .. }) => {
                assert_eq!((stick, axis), (1, 0));
            }
            other => panic!("expected axis event, got {other:?}"),
        }
    }
}
