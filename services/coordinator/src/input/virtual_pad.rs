//! One kernel Xbox-compatible controller per player. Only pass its own nodes to Docker.
use crate::input::gamepad::{GamepadEvent, RetroPadButton as B};
use evdev::{
    uinput::VirtualDevice, AbsInfo, AbsoluteAxisCode as A, AttributeSet, BusType, InputEvent,
    InputId, KeyCode as K, UinputAbsSetup,
};
use std::{fs, path::Path, time::Duration};

const KEYS: [(B, K); 10] = [
    (B::A, K::BTN_SOUTH),
    (B::B, K::BTN_EAST),
    (B::X, K::BTN_NORTH),
    (B::Y, K::BTN_WEST),
    (B::L, K::BTN_TL),
    (B::R, K::BTN_TR),
    (B::Select, K::BTN_SELECT),
    (B::Start, K::BTN_START),
    (B::L3, K::BTN_THUMBL),
    (B::R3, K::BTN_THUMBR),
];
const STICKS: [A; 4] = [A::ABS_X, A::ABS_Y, A::ABS_RX, A::ABS_RY];

pub struct Pad {
    device: VirtualDevice,
    held: u16,
    effects: [Option<(u16, u16, u16)>; 16],
    active: Option<usize>,
}

// Linux exposes this name in sysfs. Keep the Xbox USB ids for SDL mappings,
// but let the runtime distinguish sessions without sharing a raw session id.
pub(crate) fn pad_name(id: &str) -> String {
    use sha2::{Digest, Sha256};
    let tag = format!("{:x}", Sha256::digest(format!("pad/{id}")));
    format!("Microsoft X-Box 360 pad [Streamarr {}]", &tag[..16])
}

impl Pad {
    pub fn create(dir: &Path) -> anyhow::Result<(Self, Vec<String>)> {
        let mut keys = AttributeSet::<K>::new();
        for (_, k) in KEYS {
            keys.insert(k);
        }
        keys.insert(K::BTN_MODE);
        let id = dir
            .file_name()
            .and_then(|v| v.to_str())
            .ok_or_else(|| anyhow::anyhow!("Missing input session"))?;
        crate::runtime::sockets::check_session_id(id)?;
        let marker = pad_name(id);
        let mut builder = VirtualDevice::builder()?
            .name(&marker)
            .input_id(InputId::new(BusType::BUS_USB, 0x045e, 0x028e, 0x0114))
            .with_keys(&keys)?
            .with_ff(&AttributeSet::from_iter([evdev::FFEffectCode::FF_RUMBLE]))?
            .with_ff_effects_max(16);
        for (axis, min, max) in STICKS.map(|a| (a, -32768, 32767)).into_iter().chain([
            (A::ABS_Z, 0, 255),
            (A::ABS_RZ, 0, 255),
            (A::ABS_HAT0X, -1, 1),
            (A::ABS_HAT0Y, -1, 1),
        ]) {
            builder = builder.with_absolute_axis(&UinputAbsSetup::new(
                axis,
                AbsInfo::new(0, min, max, 0, 0, 0),
            ))?;
        }
        let mut device = builder.build()?;
        let sys = device.get_syspath()?;
        let data = dir.join("udev/data");
        fs::create_dir_all(&data)?;
        for _ in 0..50 {
            std::thread::sleep(Duration::from_millis(20));
            let mut nodes = vec![];
            for entry in fs::read_dir(&sys)? {
                let entry = entry?;
                let name = entry.file_name().to_string_lossy().to_string();
                if !(name.starts_with("event") || name.starts_with("js")) {
                    continue;
                }
                let path = format!("/dev/input/{name}");
                let key = format!("c{}", fs::read_to_string(entry.path().join("dev"))?.trim());
                // Only describe the virtual pad we just created. No physical
                // input nodes or host udev database are mounted here.
                fs::write(data.join(&key), b"E:ID_INPUT=1\nE:ID_INPUT_JOYSTICK=1\nE:ID_BUS=usb\nE:ID_VENDOR_ID=045e\nE:ID_MODEL_ID=028e\n")?;
                nodes.push(path);
            }
            if nodes.iter().any(|n| n.contains("/event")) {
                return Ok((
                    Self {
                        device,
                        held: 0,
                        effects: [None; 16],
                        active: None,
                    },
                    nodes,
                ));
            }
        }
        anyhow::bail!("No event node for the new virtual gamepad")
    }
    // Only this task reads uinput. Poll before fetch_events to avoid blocking on idle pads.
    pub fn feedback(&mut self, player: usize) -> Option<String> {
        use evdev::{EventSummary, FFEffectKind, UInputCode};
        use std::os::fd::AsRawFd;
        let mut fd = libc::pollfd {
            fd: self.device.as_raw_fd(),
            events: libc::POLLIN,
            revents: 0,
        };
        // SAFETY: fd is a single live pollfd backed by the owned virtual device.
        if unsafe { libc::poll(&mut fd, 1, 0) } != 1 || fd.revents & libc::POLLIN == 0 {
            return None;
        }
        let events: Vec<_> = self.device.fetch_events().ok()?.collect();
        let mut result = None;
        for event in events {
            match event.destructure() {
                EventSummary::UInput(e, UInputCode::UI_FF_UPLOAD, _) => {
                    let Ok(mut upload) = self.device.process_ff_upload(e) else {
                        continue;
                    };
                    upload.set_retval(-libc::EINVAL);
                    let effect = upload.effect();
                    if let FFEffectKind::Rumble {
                        strong_magnitude,
                        weak_magnitude,
                    } = effect.kind
                    {
                        let id = if upload.effect_id() < 0 {
                            self.effects.iter().position(Option::is_none)
                        } else {
                            Some(upload.effect_id() as usize)
                        };
                        if let Some(i) = id.filter(|i| *i < self.effects.len()) {
                            self.effects[i] =
                                Some((strong_magnitude, weak_magnitude, effect.replay.length));
                            upload.set_effect_id(i as i16);
                            upload.set_retval(0);
                            if self.active == Some(i) {
                                result = self.effects[i];
                            }
                        }
                    }
                }
                EventSummary::UInput(e, UInputCode::UI_FF_ERASE, _) => {
                    let Ok(mut erase) = self.device.process_ff_erase(e) else {
                        continue;
                    };
                    let i = erase.effect_id() as usize;
                    if let Some(slot) = self.effects.get_mut(i) {
                        *slot = None;
                        if self.active == Some(i) {
                            self.active = None;
                            result = Some((0, 0, 0));
                        }
                        erase.set_retval(0);
                    }
                }
                EventSummary::ForceFeedback(_, id, value) => {
                    let i = id.0 as usize;
                    if value > 0 {
                        if let Some(Some(effect)) = self.effects.get(i) {
                            self.active = Some(i);
                            result = Some(*effect);
                        }
                    } else if self.active == Some(i) {
                        self.active = None;
                        result = Some((0, 0, 0));
                    }
                }
                _ => {}
            }
        }
        result.map(|(low,high,duration)|serde_json::json!({"type":"rumble","player":player,"low":low,"high":high,"duration":duration}).to_string())
    }
    pub fn trigger(&mut self, right: bool, value: u8) {
        let axis = if right { A::ABS_RZ } else { A::ABS_Z };
        let _ = self
            .device
            .emit(&[InputEvent::new(3, axis.0, value.into())]);
    }
    pub fn apply(&mut self, event: GamepadEvent) {
        if let Some(e) = translate(&mut self.held, event) {
            if let Err(e) = self.device.emit(&[e]) {
                log::warn!("Gamepad write failed: {e}");
            }
        }
    }
    pub fn release(&mut self) {
        self.held = 0;
        let events: Vec<_> = KEYS
            .map(|(_, k)| InputEvent::new(1, k.0, 0))
            .into_iter()
            .chain([InputEvent::new(1, K::BTN_MODE.0, 0)])
            .chain(
                STICKS
                    .into_iter()
                    .chain([A::ABS_Z, A::ABS_RZ, A::ABS_HAT0X, A::ABS_HAT0Y])
                    .map(|a| InputEvent::new(3, a.0, 0)),
            )
            .collect();
        let _ = self.device.emit(&events);
    }
}
fn translate(held: &mut u16, event: GamepadEvent) -> Option<InputEvent> {
    match event {
        GamepadEvent::Guide { pressed } => {
            Some(InputEvent::new(1, K::BTN_MODE.0, i32::from(pressed)))
        }
        GamepadEvent::Axis {
            stick: stick @ 0..=1,
            axis: axis @ 0..=1,
            value,
        } => Some(InputEvent::new(
            3,
            STICKS[(stick * 2 + axis) as usize].0,
            value.into(),
        )),
        GamepadEvent::Axis { .. } => None,
        GamepadEvent::Button { button, pressed } => {
            if pressed {
                *held |= button.bit()
            } else {
                *held &= !button.bit()
            }
            let down = |b: B| i32::from(*held & b.bit() != 0);
            let (axis, value) = match button {
                B::Up | B::Down => (A::ABS_HAT0Y, down(B::Down) - down(B::Up)),
                B::Left | B::Right => (A::ABS_HAT0X, down(B::Right) - down(B::Left)),
                B::L2 => (A::ABS_Z, 255 * down(button)),
                B::R2 => (A::ABS_RZ, 255 * down(button)),
                _ => {
                    return Some(InputEvent::new(
                        1,
                        KEYS.iter().find(|(b, _)| *b == button)?.1 .0,
                        pressed.into(),
                    ))
                }
            };
            Some(InputEvent::new(3, axis.0, value))
        }
    }
}
#[test]
fn guide_is_independent_of_all_sixteen_retropad_buttons() {
    let mut held = u16::MAX;
    for pressed in [true, false] {
        let event = translate(&mut held, GamepadEvent::Guide { pressed }).unwrap();
        assert_eq!(event.code(), K::BTN_MODE.0);
        assert_eq!(event.value(), i32::from(pressed));
        assert_eq!(held, u16::MAX);
    }
}

#[test]
fn opposite_directions_and_trigger() {
    let mut held = 0;
    let mut value = |button, pressed| {
        translate(&mut held, GamepadEvent::Button { button, pressed })
            .unwrap()
            .value()
    };
    assert_eq!(value(B::Left, true), -1);
    assert_eq!(value(B::Right, true), 0);
    assert_eq!(value(B::Right, false), -1);
    assert_eq!(value(B::R2, true), 255);
    assert_eq!(value(B::R2, false), 0);
}
