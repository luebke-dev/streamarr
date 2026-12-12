//! Native fullscreen playback and focused input on the game thread.
use super::game::GameOptions;
use sdl2::{
    event::{Event, WindowEvent},
    keyboard::{Mod, Scancode as S},
    mouse::MouseButton,
    video::FullscreenType,
};
use serde_json::{json, Value};
use std::collections::HashSet;
use std::time::{Duration, Instant};
use streamarr_desktop_player::protocol::InputMessage as Input;

fn browser_key(scan: S) -> Option<String> {
    let n = scan as i32;
    if (4..=29).contains(&n) {
        return Some(format!("Key{}", (b'A' + (n - 4) as u8) as char));
    }
    if (30..=39).contains(&n) {
        return Some(format!("Digit{}", (n - 29) % 10));
    }
    if (58..=69).contains(&n) {
        return Some(format!("F{}", n - 57));
    }
    if (89..=98).contains(&n) {
        return Some(format!("Numpad{}", (n - 88) % 10));
    }
    Some(
        match scan {
            S::Return => "Enter",
            S::LCtrl => "ControlLeft",
            S::RCtrl => "ControlRight",
            S::LShift => "ShiftLeft",
            S::RShift => "ShiftRight",
            S::LAlt => "AltLeft",
            S::RAlt => "AltRight",
            S::LGui => "MetaLeft",
            S::RGui => "MetaRight",
            S::Up => "ArrowUp",
            S::Left => "ArrowLeft",
            S::Right => "ArrowRight",
            S::Down => "ArrowDown",
            S::LeftBracket => "BracketLeft",
            S::RightBracket => "BracketRight",
            S::Apostrophe => "Quote",
            S::Grave => "Backquote",
            S::NonUsBackslash => "IntlBackslash",
            S::KpEnter => "NumpadEnter",
            S::KpPlus => "NumpadAdd",
            S::KpMinus => "NumpadSubtract",
            S::KpDivide => "NumpadDivide",
            S::KpMultiply => "NumpadMultiply",
            S::KpPeriod => "NumpadDecimal",
            S::Equals => "Equal",
            S::Space
            | S::Escape
            | S::Backspace
            | S::Tab
            | S::CapsLock
            | S::Delete
            | S::Insert
            | S::PageUp
            | S::PageDown
            | S::Home
            | S::End
            | S::Minus
            | S::Period
            | S::Comma
            | S::Slash
            | S::Backslash
            | S::Semicolon
            | S::Pause
            | S::ScrollLock
            | S::PrintScreen => return Some(format!("{scan:?}")),
            _ => return None,
        }
        .into(),
    )
}

pub struct Window {
    pub canvas: sdl2::render::WindowCanvas,
    events: sdl2::EventPump,
    mouse: sdl2::mouse::MouseUtil,
    held: HashSet<String>,
    buttons: HashSet<u32>,
    pads: Vec<SessionPad>,
    options: GameOptions,
    overlay: Option<(Vec<u8>, u32, u32)>,
    released: bool,
    cursor: bool,
    clipped: bool,
    status_until: Option<Instant>,
    fullscreen: bool,
    capture: bool,
    visible: bool,
}

impl Window {
    pub fn rumble(&mut self, player: usize, low: u16, high: u16, duration: u32) {
        if duration > 0
            && (!self.options.rumble
                || !(self.options.background_pad || self.canvas.window().has_input_focus()))
        {
            return;
        }
        if let Some(pad) = self.pads.get_mut(player).and_then(|slot| slot.pad.as_mut()) {
            let _ = pad.set_rumble(low, high, duration);
        }
    }

    pub fn new(options: GameOptions) -> Result<Self, String> {
        let sdl = sdl2::init()?;
        sdl2::hint::set(
            "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS",
            if options.background_pad { "1" } else { "0" },
        );
        sdl2::hint::set("SDL_MOUSE_FOCUS_CLICKTHROUGH", "1");
        let video = sdl.video()?;
        if options.keep_awake {
            video.disable_screen_saver();
        } else {
            video.enable_screen_saver();
        }
        log::info!("Spielvideo über {}", video.current_video_driver());
        let window = video
            .window(
                "Streamarr · F11 Vollbild · Strg+Alt+Umschalt+Q Beenden",
                1280,
                720,
            )
            .position_centered()
            .resizable()
            .allow_highdpi()
            .hidden()
            .build()
            .map_err(|e| e.to_string())?;
        let builder = window.into_canvas().accelerated();
        let builder = if options.vsync {
            builder.present_vsync()
        } else {
            builder
        };
        let canvas = builder.build().map_err(|e| e.to_string())?;
        Ok(Self {
            canvas,
            events: sdl.event_pump()?,
            mouse: sdl.mouse(),
            held: HashSet::new(),
            buttons: HashSet::new(),
            pads: (0..options.controllers.clamp(1, 4))
                .map(|_| SessionPad::new(&sdl))
                .collect(),
            capture: options.relative,
            fullscreen: options.fullscreen && std::env::var_os("STREAMARR_GAME_WINDOWED").is_none(),
            released: false,
            clipped: false,
            cursor: true,
            overlay: None,
            status_until: None,
            options,
            visible: false,
        })
    }

    pub fn has_controller(&self) -> bool {
        self.pads.iter().any(|p| p.pad.is_some())
    }

    pub fn toggle_fullscreen(&mut self) -> Result<(), String> {
        let mode = if self.canvas.window().fullscreen_state() == FullscreenType::Off {
            FullscreenType::Desktop
        } else {
            FullscreenType::Off
        };
        self.canvas.window_mut().set_fullscreen(mode)
    }

    pub fn show(&mut self) -> Result<(), String> {
        if !self.visible {
            self.canvas.window_mut().show();
            if self.fullscreen {
                self.canvas
                    .window_mut()
                    .set_fullscreen(FullscreenType::Desktop)?;
            }
            self.apply_capture();
            self.visible = true;
        }
        Ok(())
    }

    fn apply_capture(&mut self) {
        self.mouse
            .set_relative_mouse_mode(self.capture && !self.released);
        self.mouse
            .show_cursor(self.released || (!self.capture && self.cursor));
        self.canvas
            .window_mut()
            .set_keyboard_grab(self.options.grab_keyboard && !self.released);
        self.canvas
            .window_mut()
            .set_mouse_grab(self.clipped && !self.released);
    }
    fn release(&mut self, send: &mut impl FnMut(Input)) {
        for code in self.held.drain() {
            send(Input::Key {
                code,
                pressed: false,
            });
        }
        for button in self.buttons.drain() {
            send(Input::MouseButton {
                button,
                pressed: false,
            });
        }
    }
    pub fn poll(
        &mut self,
        mut send: impl FnMut(Input),
        mut send_pad: impl FnMut(usize, Value) -> bool,
    ) -> Result<bool, String> {
        while let Some(event) = self.events.poll_event() {
            match event {
                Event::Quit { .. }
                | Event::Window {
                    win_event: WindowEvent::Close,
                    ..
                } => return Ok(false),
                Event::Window {
                    win_event: WindowEvent::FocusLost,
                    ..
                } => {
                    self.mouse.set_relative_mouse_mode(false);
                    self.release(&mut send);
                }
                Event::Window {
                    win_event: WindowEvent::FocusGained,
                    ..
                } => self.apply_capture(),
                Event::KeyDown {
                    scancode: Some(sc),
                    keymod,
                    repeat: false,
                    ..
                } => {
                    let chord = keymod.intersects(Mod::LCTRLMOD | Mod::RCTRLMOD)
                        && keymod.intersects(Mod::LALTMOD | Mod::RALTMOD)
                        && keymod.intersects(Mod::LSHIFTMOD | Mod::RSHIFTMOD);
                    if chord
                        && matches!(
                            sc,
                            S::Q | S::Z | S::X | S::S | S::M | S::C | S::K | S::D | S::L
                        )
                    {
                        self.release(&mut send);
                        match sc {
                            S::Q => return Ok(false),
                            S::Z => self.released = !self.released,
                            S::M => {
                                self.capture = !self.capture;
                                self.released = false;
                            }
                            S::X => self.toggle_fullscreen()?,
                            S::S => {
                                self.options.stats = !self.options.stats;
                                self.overlay = None;
                            }
                            S::K => self.options.grab_keyboard = !self.options.grab_keyboard,
                            S::C => self.cursor = !self.cursor,
                            S::L => self.clipped = !self.clipped,
                            S::D => self.canvas.window_mut().minimize(),
                            _ => {}
                        }
                        self.apply_capture();
                    } else if sc == S::F11 {
                        self.toggle_fullscreen()?;
                    } else if self.released {
                        continue;
                    } else if let Some(code) = browser_key(sc) {
                        self.held.insert(code.clone());
                        send(Input::Key {
                            code,
                            pressed: true,
                        });
                    }
                }
                Event::KeyUp {
                    scancode: Some(sc), ..
                } => {
                    if let Some(code) = browser_key(sc) {
                        if self.held.remove(&code) {
                            send(Input::Key {
                                code,
                                pressed: false,
                            });
                        }
                    }
                }
                Event::MouseMotion {
                    x, y, xrel, yrel, ..
                } => {
                    if self.released {
                        continue;
                    }
                    if self.capture {
                        let speed = self.options.mouse_speed.clamp(0.1, 3.);
                        send(Input::MouseMove {
                            dx: f64::from(xrel) * speed,
                            dy: f64::from(yrel) * speed,
                        });
                    } else {
                        let (w, h) = self.canvas.logical_size();
                        if w > 0 && h > 0 {
                            send(Input::MouseAbs {
                                x: x.into(),
                                y: y.into(),
                                w: w.into(),
                                h: h.into(),
                            });
                        }
                    }
                }
                Event::MouseButtonDown { mouse_btn, .. }
                | Event::MouseButtonUp { mouse_btn, .. } => {
                    let pressed = matches!(event, Event::MouseButtonDown { .. });
                    if self.released {
                        if pressed {
                            self.released = false;
                            self.apply_capture();
                        }
                        continue;
                    }
                    let button = match mouse_btn {
                        MouseButton::Left => {
                            if self.options.swap_mouse {
                                2
                            } else {
                                0
                            }
                        }
                        MouseButton::Middle => 1,
                        MouseButton::Right => {
                            if self.options.swap_mouse {
                                0
                            } else {
                                2
                            }
                        }
                        MouseButton::X1 => 3,
                        MouseButton::X2 => 4,
                        _ => continue,
                    };
                    if pressed {
                        self.buttons.insert(button);
                    } else {
                        self.buttons.remove(&button);
                    }
                    send(Input::MouseButton { button, pressed });
                }
                Event::MouseWheel { x, y, .. } if !self.released => send(Input::Wheel {
                    dx: (x * 120).into(),
                    dy: (y * if self.options.reverse_scroll {
                        120
                    } else {
                        -120
                    })
                    .into(),
                }),
                _ => {}
            }
        }
        let active = self.visible
            && !self.released
            && (self.options.background_pad || self.canvas.window().has_input_focus());
        let mut assigned: HashSet<_> = self
            .pads
            .iter()
            .filter_map(|p| p.pad.as_ref().map(|g| g.instance_id()))
            .collect();
        for (index, pad) in self.pads.iter_mut().enumerate() {
            pad.poll(active, &self.options, &mut assigned, |event| {
                send_pad(index, event)
            });
        }
        Ok(true)
    }
    pub fn update_stats(&mut self, (w, h): (u32, u32), fps: f64, mbps: f64, lost: u64, loss: bool) {
        if loss && self.options.warnings {
            self.status_until = Some(Instant::now() + Duration::from_secs(3));
        }
        let warning = self.status_until.is_some_and(|t| t > Instant::now());
        self.overlay = None;
        if !self.options.stats && !warning {
            return;
        }
        let text = format!(
            "{w} × {h}   {fps:.0} FPS   {mbps:.1} Mbit/s   RTP −{lost}   {}",
            if self.pads.iter().any(|p| p.mouse_mode) {
                "Pad → Maus"
            } else if self.has_controller() {
                "Pad"
            } else {
                ""
            }
        );
        #[cfg(windows)]
        {
            self.overlay = streamarr_desktop_player::windows_overlay::render(&text, warning);
        }
        #[cfg(target_os = "linux")]
        {
            use gtk::cairo::{Context, Format, ImageSurface};
            let Ok(mut surface) = ImageSurface::create(Format::ARgb32, 630, 42) else {
                return;
            };
            let Ok(ctx) = Context::new(&surface) else {
                return;
            };
            ctx.set_source_rgb(if warning { 0.51 } else { 0.04 }, 0.09, 0.12);
            let _ = ctx.paint();
            ctx.set_source_rgb(0.96, 0.99, 1.);
            ctx.set_font_size(20.);
            ctx.move_to(12., 28.);
            let _ = ctx.show_text(&text);
            drop(ctx);
            if let Ok(data) = surface.data() {
                self.overlay = Some((data.to_vec(), 630, 42));
            };
        }
    }
    pub fn draw_overlay(&mut self) {
        let Some((bytes, w, h)) = self.overlay.as_ref() else {
            return;
        };
        let creator = self.canvas.texture_creator();
        if let Ok(mut tex) =
            creator.create_texture_streaming(sdl2::pixels::PixelFormatEnum::ARGB8888, *w, *h)
        {
            if tex.update(None, bytes, 4 * (*w as usize)).is_ok() {
                let _ = self
                    .canvas
                    .copy(&tex, None, sdl2::rect::Rect::new(14, 14, *w, *h));
            }
        };
    }
}

// SDL owns the focused game window and receives hotplug events even while the
// separate webview is backgrounded. Keep a single player state across reconnects.
use sdl2::controller::{Axis, Button, GameController};

struct SessionPad {
    api: Option<sdl2::GameControllerSubsystem>,
    pad: Option<GameController>,
    last_scan: Option<std::time::Instant>,
    buttons: [bool; 16],
    axes: [i16; 4],
    triggers: [Option<u8>; 2],
    mouse_mode: bool,
    mouse_buttons: [bool; 3],
    start_at: Option<Instant>,
    last_move: Instant,
}

impl SessionPad {
    fn new(sdl: &sdl2::Sdl) -> Self {
        Self {
            api: sdl
                .game_controller()
                .map_err(|e| log::warn!("SDL Controller: {e}"))
                .ok(),
            pad: None,
            last_scan: None,
            buttons: [false; 16],
            axes: [0; 4],
            triggers: [Some(0); 2],
            mouse_mode: false,
            mouse_buttons: [false; 3],
            start_at: None,
            last_move: Instant::now(),
        }
    }

    fn poll(
        &mut self,
        focused: bool,
        options: &GameOptions,
        assigned: &mut HashSet<u32>,
        mut send: impl FnMut(Value) -> bool,
    ) {
        if self.pad.as_ref().is_some_and(|p| !p.attached()) {
            self.pad = None;
            self.mouse_mode = false;
            self.start_at = None;
            self.last_scan = None;
        }
        if self.pad.is_none()
            && self
                .last_scan
                .map_or(true, |t| t.elapsed().as_millis() > 500)
        {
            self.last_scan = Some(std::time::Instant::now());
            if let Some(api) = self.api.as_ref() {
                self.pad = (0..api.num_joysticks().unwrap_or_default())
                    .filter(|&id| api.is_game_controller(id))
                    .filter_map(|id| api.open(id).ok())
                    .find(|p| assigned.insert(p.instance_id()));
                if let Some(p) = self.pad.as_ref() {
                    log::info!("Spielcontroller verbunden: {}", p.name());
                }
            }
        }
        let mut buttons = [false; 16];
        let mut axes = [0; 4];
        let mut triggers = [0u8; 2];
        if let Some(pad) = self.pad.as_ref().filter(|_| focused) {
            use Button::*;
            for (i, key) in [
                (0, A),
                (1, B),
                (2, X),
                (3, Y),
                (4, LeftShoulder),
                (5, RightShoulder),
                (8, Back),
                (9, Start),
                (10, LeftStick),
                (11, RightStick),
                (12, DPadUp),
                (13, DPadDown),
                (14, DPadLeft),
                (15, DPadRight),
            ] {
                buttons[i] = pad.button(key);
            }
            if options.swap_face {
                buttons.swap(0, 1);
                buttons.swap(2, 3);
            }
            triggers = [Axis::TriggerLeft, Axis::TriggerRight]
                .map(|a| (i32::from(pad.axis(a).max(0)) * 255 / 32767) as u8);
            axes = [Axis::LeftX, Axis::LeftY, Axis::RightX, Axis::RightY].map(|a| pad.axis(a));
        }
        if options.pad_mouse && focused && self.pad.is_some() {
            if buttons[9] {
                self.start_at.get_or_insert_with(Instant::now);
                buttons[9] = false;
            } else if let Some(start) = self.start_at.take() {
                if start.elapsed() >= Duration::from_millis(750) {
                    self.mouse_mode = !self.mouse_mode;
                } else if !self.mouse_mode {
                    buttons[9] = true;
                }
            }
        } else {
            self.start_at = None;
        }
        let mouse_buttons = if self.mouse_mode {
            [buttons[0], buttons[2], buttons[1]]
        } else {
            [false; 3]
        };
        for (i, pressed) in mouse_buttons.into_iter().enumerate() {
            if self.mouse_buttons[i] != pressed
                && send(json!({"type":"mousebutton","button":i,"pressed":pressed}))
            {
                self.mouse_buttons[i] = pressed;
            }
        }
        if self.mouse_mode {
            if self.last_move.elapsed() >= Duration::from_millis(16) {
                let speed = |v: i16| {
                    if v.unsigned_abs() < 6500 {
                        0.
                    } else {
                        (f64::from(v) / 32768.).powi(3) * 24.
                    }
                };
                let (dx, dy) = (speed(axes[0]), speed(axes[1]));
                if dx != 0. || dy != 0. {
                    send(json!({"type":"mousemove","dx":dx,"dy":dy}));
                }
                self.last_move = Instant::now();
            }
            buttons = [false; 16];
            axes = [0; 4];
            triggers = [0; 2];
        }
        // A pad can already be held while the WebRTC channel is opening.
        // Cache only accepted state so the next poll retries the current input.
        for (i, value) in triggers.iter().enumerate() {
            buttons[6 + i] = *value > 64;
        }
        for (index, pressed) in buttons.into_iter().enumerate() {
            if self.buttons[index] != pressed
                && send(json!({"type":"gamepadbutton","index":index,"pressed":pressed}))
            {
                self.buttons[index] = pressed;
                // LightRays maps the digital edge to full pressure or zero.
                if (6..=7).contains(&index) {
                    self.triggers[index - 6] = None;
                }
            }
        }
        for (index, value) in triggers.into_iter().enumerate() {
            if self.buttons[6 + index] == buttons[6 + index]
                && self.triggers[index] != Some(value)
                && send(json!({"type":"gamepadtrigger","index":index,"value":value}))
            {
                self.triggers[index] = Some(value);
            }
        }
        for (i, value) in axes.into_iter().enumerate() {
            let value = if value.unsigned_abs() < (options.deadzone.clamp(0., 0.5) * 32767.) as u16
            {
                0
            } else {
                value
            };
            if (self.axes[i].abs_diff(value) > 128 || (value == 0 && self.axes[i] != 0))
                && send(
                    json!({"type":"gamepadaxis","stick":i/2,"axis":i%2,"value":(value as f64/32767.).clamp(-1.,1.)}),
                )
            {
                self.axes[i] = value;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use sdl2::sys;

    #[test]
    fn virtual_xbox_stick_shoulder_and_trigger_are_independent() {
        let sdl = sdl2::init().unwrap();
        let mut session = SessionPad::new(&sdl);
        // Keep real controllers out of this test, including after hot unplug.
        let api = session.api.take().unwrap();
        let kind = sys::SDL_JoystickType::SDL_JOYSTICK_TYPE_GAMECONTROLLER;
        // SAFETY: SDL is initialized on this thread. The virtual device has
        // all six standard axes and the first fifteen controller buttons.
        let index = unsafe { sys::SDL_JoystickAttachVirtual(kind, 6, 15, 0) };
        assert!(index >= 0, "{}", sdl2::get_error());
        let pad = api.open(index as u32).unwrap();
        // SAFETY: session owns the open pad until after the final write.
        let joystick = unsafe { sys::SDL_JoystickFromInstanceID(pad.instance_id() as i32) };
        assert!(!joystick.is_null());
        session.pad = Some(pad);
        let poll = |session: &mut SessionPad| {
            api.update();
            let mut messages = Vec::new();
            session.poll(true, &GameOptions::default(), &mut HashSet::new(), |m| {
                messages.push(m);
                true
            });
            messages
        };
        // SAFETY: all writes use valid axes/buttons of the still-attached device.
        unsafe {
            for axis in [Axis::TriggerLeft, Axis::TriggerRight] {
                assert_eq!(
                    sys::SDL_JoystickSetVirtualAxis(joystick, axis as i32, i16::MIN),
                    0
                );
            }
            assert_eq!(
                sys::SDL_JoystickSetVirtualAxis(joystick, Axis::RightX as i32, i16::MAX),
                0
            );
        }
        // The channel is not open yet. A stationary stick must be resent.
        api.update();
        session.poll(true, &GameOptions::default(), &mut HashSet::new(), |_| {
            false
        });
        assert_eq!(
            poll(&mut session),
            vec![json!({"type":"gamepadaxis","stick":1,"axis":0,"value":1.0})]
        );

        // SAFETY: same open virtual device. A joystick value of zero is half
        // pressure because the virtual trigger spans the full signed range.
        unsafe {
            assert_eq!(
                sys::SDL_JoystickSetVirtualButton(joystick, Button::RightShoulder as i32, 1),
                0
            );
            assert_eq!(
                sys::SDL_JoystickSetVirtualAxis(joystick, Axis::TriggerRight as i32, 0),
                0
            );
        }
        api.update();
        session.poll(true, &GameOptions::default(), &mut HashSet::new(), |_| {
            false
        });
        let pressed = poll(&mut session);
        assert_eq!(pressed.len(), 3);
        for button in [5, 7] {
            assert!(
                pressed.contains(&json!({"type":"gamepadbutton","index":button,"pressed":true}))
            );
        }
        let pressure = pressed
            .iter()
            .find(|m| m["type"] == "gamepadtrigger")
            .unwrap();
        assert_eq!(pressure["index"], 1);
        assert!((126..=128).contains(&pressure["value"].as_i64().unwrap()));
        assert!(poll(&mut session).is_empty());

        // SAFETY: detach the device created above. No further pointer accesses.
        assert_eq!(unsafe { sys::SDL_JoystickDetachVirtual(index) }, 0);
        let released = poll(&mut session);
        assert_eq!(released.len(), 4);
        for button in [5, 7] {
            assert!(
                released.contains(&json!({"type":"gamepadbutton","index":button,"pressed":false}))
            );
        }
        assert!(released.contains(&json!({"type":"gamepadtrigger","index":1,"value":0})));
        assert!(released.contains(&json!({"type":"gamepadaxis","stick":1,"axis":0,"value":0.0})));
        assert!(poll(&mut session).is_empty());
    }
}
