//! Constrain the pointer on GTK's parent surface. Never grab a hidden SDL
//! window. The compositor owns activation and releases the pointer on focus loss.
use crate::render::wl::{Bound, State};
use std::sync::{Arc, Mutex};
use wayland_client::{
    delegate_noop,
    protocol::{
        wl_keyboard::{self, WlKeyboard},
        wl_pointer::WlPointer,
        wl_seat::{self, WlSeat},
        wl_surface::WlSurface,
    },
    Connection, Dispatch, QueueHandle, WEnum,
};
use wayland_protocols::wp::{
    pointer_constraints::zv1::client::{
        zwp_confined_pointer_v1::{self, ZwpConfinedPointerV1},
        zwp_locked_pointer_v1::{self, ZwpLockedPointerV1},
        zwp_pointer_constraints_v1::{Lifetime, ZwpPointerConstraintsV1},
    },
    relative_pointer::zv1::client::{
        zwp_relative_pointer_manager_v1::ZwpRelativePointerManagerV1,
        zwp_relative_pointer_v1::{self, ZwpRelativePointerV1},
    },
};

delegate_noop!(State: ignore WlPointer);
delegate_noop!(State: ignore ZwpPointerConstraintsV1);
delegate_noop!(State: ignore ZwpRelativePointerManagerV1);

#[derive(Default)]
struct Motion {
    event_ms: Option<u32>,
    available: bool,
    has_keyboard: bool,
    movement: Movement,
    locked: bool,
    dx: f64,
    dy: f64,
}
type Shared = Arc<Mutex<Motion>>;

impl Dispatch<WlSeat, Shared> for State {
    fn event(
        _: &mut Self,
        _: &WlSeat,
        event: wl_seat::Event,
        data: &Shared,
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        if let wl_seat::Event::Capabilities {
            capabilities: WEnum::Value(caps),
        } = event
        {
            let mut m = data.lock().unwrap();
            m.available = caps.contains(wl_seat::Capability::Pointer);
            m.has_keyboard = caps.contains(wl_seat::Capability::Keyboard);
        }
    }
}

use streamarr_desktop_player::keymap::browser_code;
#[derive(Default)]
struct Movement {
    shortcuts: std::collections::HashSet<String>,
    focused: bool,
    active: bool,
    held: std::collections::BTreeSet<&'static str>,
    pending: Vec<(&'static str, bool)>,
}
impl Movement {
    const MODIFIERS: [&'static str; 6] = [
        "ControlLeft",
        "ControlRight",
        "AltLeft",
        "AltRight",
        "ShiftLeft",
        "ShiftRight",
    ];

    fn reconcile(&mut self) {
        // A HUD transition or a lost transport can swallow key-up events.
        for code in ["KeyW", "KeyA", "KeyS", "KeyD"]
            .into_iter()
            .chain(Self::MODIFIERS)
        {
            if !self.held.contains(code) && !self.pending.contains(&(code, false)) {
                self.pending.push((code, false));
            }
        }
        self.pending
            .extend(self.held.iter().map(|&code| (code, true)));
    }

    fn transition(&mut self, key: u32, down: bool) {
        if !self.active || !self.focused {
            return;
        }
        let Some(code) = browser_code(key) else {
            return;
        };
        if down {
            let modifier = |name: &str| self.held.iter().any(|k| k.starts_with(name));
            let ctrl = modifier("Control");
            let chord = ctrl && modifier("Alt") && modifier("Shift");
            // Keep the shell's overlay and fullscreen shortcuts local.
            if code == "F11"
                || (chord
                    && if self.shortcuts.is_empty() {
                        matches!(
                            code,
                            "KeyX"
                                | "KeyM"
                                | "KeyA"
                                | "KeyB"
                                | "KeyP"
                                | "KeyQ"
                                | "KeyS"
                                | "KeyD"
                                | "Space"
                                | "ArrowLeft"
                                | "ArrowRight"
                                | "PageUp"
                                | "PageDown"
                                | "KeyI"
                                | "KeyU"
                                | "KeyV"
                                | "Backspace"
                        )
                    } else {
                        self.shortcuts.contains(code)
                    })
            {
                if chord {
                    for modifier in Self::MODIFIERS {
                        if self.held.remove(modifier) {
                            self.pending.push((modifier, false));
                        }
                    }
                }
                return;
            }
            if !self.held.insert(code) {
                return;
            }
        } else if !self.held.remove(code) {
            return;
        }
        self.pending.push((code, down));
    }
    fn reset(&mut self) {
        // Keep pending releases even if focus loss and HUD teardown coincide.
        self.pending.retain(|(_, pressed)| !*pressed);
        for code in std::mem::take(&mut self.held) {
            self.pending.push((code, false));
        }
    }
}
impl Dispatch<WlKeyboard, (WlSurface, Shared)> for State {
    fn event(
        _: &mut Self,
        _: &WlKeyboard,
        event: wl_keyboard::Event,
        data: &(WlSurface, Shared),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        let mut m = data.1.lock().unwrap();
        if let wl_keyboard::Event::Key { time, .. } = &event {
            if m.movement.active && m.movement.focused {
                m.event_ms = Some(*time);
            }
        }
        let movement = &mut m.movement;
        match event {
            wl_keyboard::Event::Enter { surface, .. } => movement.focused = surface == data.0,
            wl_keyboard::Event::Leave { .. } => {
                movement.focused = false;
                movement.reset();
            }
            wl_keyboard::Event::Key {
                key,
                state: WEnum::Value(state),
                ..
            } => movement.transition(key, state == wl_keyboard::KeyState::Pressed),
            _ => {}
        }
    }
}
impl Dispatch<ZwpConfinedPointerV1, ()> for State {
    fn event(
        _: &mut Self,
        _: &ZwpConfinedPointerV1,
        event: zwp_confined_pointer_v1::Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        if matches!(event, zwp_confined_pointer_v1::Event::Confined) {
            log::info!("Spielmaus auf das Hauptfenster begrenzt");
        }
    }
}
impl Dispatch<ZwpLockedPointerV1, Shared> for State {
    fn event(
        _: &mut Self,
        _: &ZwpLockedPointerV1,
        event: zwp_locked_pointer_v1::Event,
        data: &Shared,
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        let mut motion = data.lock().unwrap();
        motion.locked = matches!(event, zwp_locked_pointer_v1::Event::Locked);
        if motion.locked {
            log::info!("Relative Spielmaus im Hauptfenster aktiv");
        }
        motion.dx = 0.;
        motion.dy = 0.;
    }
}
impl Dispatch<ZwpRelativePointerV1, Shared> for State {
    fn event(
        _: &mut Self,
        _: &ZwpRelativePointerV1,
        event: zwp_relative_pointer_v1::Event,
        data: &Shared,
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        if let zwp_relative_pointer_v1::Event::RelativeMotion {
            utime_hi,
            utime_lo,
            dx_unaccel,
            dy_unaccel,
            ..
        } = event
        {
            let mut motion = data.lock().unwrap();
            if motion.locked {
                motion.event_ms =
                    Some(((((utime_hi as u64) << 32) | utime_lo as u64) / 1000) as u32);
                motion.dx += dx_unaccel;
                motion.dy += dy_unaccel;
            }
        }
    }
}
enum Grab {
    Confined(ZwpConfinedPointerV1),
    Relative(ZwpLockedPointerV1, ZwpRelativePointerV1),
}
impl Drop for Grab {
    fn drop(&mut self) {
        match self {
            Self::Confined(c) => c.destroy(),
            Self::Relative(lock, relative) => {
                relative.destroy();
                lock.destroy();
            }
        }
    }
}
pub(super) struct GamePointer {
    queue: QueueHandle<State>,
    parent: WlSurface,
    connection: Connection,
    manager: ZwpPointerConstraintsV1,
    relative: Option<ZwpRelativePointerManagerV1>,
    seat: WlSeat,
    pointer: Option<WlPointer>,
    keyboard: Option<WlKeyboard>,
    grab: Option<Grab>,
    motion: Shared,
}
impl GamePointer {
    pub fn new(bound: &Bound) -> Result<Self, String> {
        let queue = bound.queue.handle();
        let motion = Shared::default();
        let manager = bound
            .globals
            .bind(&queue, 1..=1, ())
            .map_err(|e| format!("pointer_constraints: {e}"))?;
        let relative = bound.globals.bind(&queue, 1..=1, ()).ok();
        let seat = bound
            .globals
            .bind(&queue, 5..=7, motion.clone())
            .map_err(|e| format!("wl_seat: {e}"))?;
        Ok(Self {
            queue,
            parent: bound.parent.clone(),
            connection: bound.connection.clone(),
            manager,
            relative,
            seat,
            pointer: None,
            keyboard: None,
            grab: None,
            motion,
        })
    }

    pub fn set_shortcuts(&self, bindings: &std::collections::HashMap<String, String>) {
        self.motion.lock().unwrap().movement.shortcuts = bindings.keys().cloned().collect();
    }
    // Use physical seat events for movement on the focused game surface only.
    // Release every held key on focus loss, including shortcut modifiers.
    pub fn movement(&mut self, active: bool, mut send: impl FnMut(&str, bool)) -> bool {
        let mut m = self.motion.lock().unwrap();
        if self.keyboard.is_none() && m.has_keyboard {
            self.keyboard = Some(
                self.seat
                    .get_keyboard(&self.queue, (self.parent.clone(), self.motion.clone())),
            );
            let _ = self.connection.flush();
        }
        let enabled = active && m.has_keyboard;
        let movement = &mut m.movement;
        if enabled != movement.active {
            movement.active = enabled;
            movement.reset();
            if enabled {
                movement.reconcile();
            }
        }
        for (code, pressed) in movement.pending.drain(..) {
            send(code, pressed);
        }
        enabled && movement.focused
    }
    pub fn reset_transport(&mut self) {
        let mut m = self.motion.lock().unwrap();
        m.dx = 0.;
        m.dy = 0.;
        m.event_ms = None;
        let keys = &mut m.movement;
        keys.pending.clear();
        if keys.focused && keys.active {
            keys.reconcile();
        }
    }
    // Linux Wayland seat timestamps use CLOCK_MONOTONIC, wrapping at 32 bits.
    pub fn input_delay(&self) -> Option<f64> {
        let event = self.motion.lock().unwrap().event_ms.take()?;
        let mut now = libc::timespec {
            tv_sec: 0,
            tv_nsec: 0,
        };
        if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut now) } != 0 {
            return None;
        }
        let elapsed =
            ((now.tv_sec as u64 * 1000 + now.tv_nsec as u64 / 1000000) as u32).wrapping_sub(event);
        (elapsed < 2000).then_some(elapsed as f64)
    }
    // Let the WebView request pointer lock if Wayland cannot supply raw motion.
    pub fn supports_mode(&self, relative: bool) -> bool {
        !relative || self.relative.is_some()
    }

    pub fn update(&mut self, active: bool, relative: bool) -> Option<(f64, f64)> {
        let mut m = self.motion.lock().unwrap();
        let mode_changed = self
            .grab
            .as_ref()
            .is_some_and(|g| matches!(g, Grab::Relative(..)) != relative);
        if !active || !m.available || mode_changed {
            if self.grab.take().is_some() {
                log::info!("Spielmaus freigegeben");
                m.locked = false;
                m.dx = 0.;
                m.dy = 0.;
                let _ = self.connection.flush();
            }
            if !m.available {
                if let Some(p) = self.pointer.take() {
                    p.release()
                }
            }
            return None;
        }
        if self.grab.is_none() {
            let pointer = self
                .pointer
                .get_or_insert_with(|| self.seat.get_pointer(&self.queue, ()));
            self.grab = Some(
                if let Some(manager) = self.relative.as_ref().filter(|_| relative) {
                    let rel =
                        manager.get_relative_pointer(pointer, &self.queue, self.motion.clone());
                    let lock = self.manager.lock_pointer(
                        &self.parent,
                        pointer,
                        None,
                        Lifetime::Persistent,
                        &self.queue,
                        self.motion.clone(),
                    );
                    Grab::Relative(lock, rel)
                } else {
                    Grab::Confined(self.manager.confine_pointer(
                        &self.parent,
                        pointer,
                        None,
                        Lifetime::Persistent,
                        &self.queue,
                        (),
                    ))
                },
            );
            let _ = self.connection.flush();
        }
        if !m.locked || (m.dx == 0. && m.dy == 0.) {
            return None;
        }
        let delta = (m.dx, m.dy);
        m.dx = 0.;
        m.dy = 0.;
        Some(delta)
    }
}
impl Drop for GamePointer {
    fn drop(&mut self) {
        self.grab.take();
        if let Some(p) = self.pointer.take() {
            p.release()
        }
        if let Some(k) = self.keyboard.take() {
            k.release()
        }
        self.seat.release();
        if let Some(r) = &self.relative {
            r.destroy()
        }
        self.manager.destroy();
        let _ = self.connection.flush();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_full_toolbar_chord_consumes_m() {
        let mut m = Movement {
            active: true,
            focused: true,
            ..Default::default()
        };
        // Linux evdev codes for Ctrl, Alt, Shift and M.
        for key in [29, 56, 42] {
            m.transition(key, true);
        }
        m.pending.clear();
        m.transition(50, true);
        m.transition(50, false);
        assert_eq!(
            m.pending,
            [
                ("ControlLeft", false),
                ("AltLeft", false),
                ("ShiftLeft", false)
            ]
        );
        assert!(m.held.is_empty());
        for key in [42, 56] {
            m.transition(key, false);
        }
        m.pending.clear();
        m.transition(50, true);
        m.transition(50, false);
        assert_eq!(m.pending, [("KeyM", true), ("KeyM", false)]);
    }
    #[test]
    fn shortcut_and_focus_loss_do_not_leave_held_keys() {
        let mut m = Movement {
            active: true,
            focused: true,
            shortcuts: ["Space".to_string()].into(),
            ..Default::default()
        };
        for k in [17, 29, 56, 42, 57, 50] {
            m.transition(k, true);
        }
        assert!(!m.held.contains("Space"));
        assert!(m.held.contains("KeyM"));
        m.pending.clear();
        m.focused = false;
        m.reset();
        m.reset();
        assert_eq!(m.pending.len(), 2);
        assert!(m.pending.iter().all(|(_, p)| !*p));
    }
    #[test]
    fn reconnect_releases_stale_modifiers_but_keeps_physical_shift() {
        let mut m = Movement {
            active: true,
            focused: true,
            ..Default::default()
        };
        m.transition(42, true);
        m.pending.clear();
        m.reconcile();
        assert!(m.pending.contains(&("ControlLeft", false)));
        assert!(m.pending.contains(&("AltRight", false)));
        assert!(!m.pending.contains(&("ShiftLeft", false)));
        assert_eq!(m.pending.last(), Some(&("ShiftLeft", true)));
    }
    #[test]
    fn movement_uses_physical_edges_and_releases_on_reset() {
        let mut m = Movement {
            active: true,
            focused: true,
            ..Default::default()
        };
        for (key, code) in [(17, "KeyW"), (42, "ShiftLeft"), (57, "Space"), (16, "KeyQ")] {
            m.transition(key, true);
            m.transition(key, true);
            m.transition(key, false);
            assert_eq!(m.pending, [(code, true), (code, false)]);
            m.pending.clear();
        }
        m.transition(17, true);
        m.reset();
        m.reset();
        assert_eq!(m.pending, [("KeyW", false)]);
        m.focused = false;
        m.transition(17, true);
        assert!(m.held.is_empty());
    }
}
