//! Native fullscreen playback and focused input on the game thread.
use super::game::{GameHud, GameOptions, PictureLayout};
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
use tauri::{Emitter, Manager};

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
    pub app: Option<tauri::AppHandle>,
    pub layout: PictureLayout,
    pub picture_dirty: bool,
    pub picture_visible: bool,
    picture_drag: Option<(i32, i32)>,
    picture_buttons: Option<(Vec<u8>, u32, u32)>,
    pub canvas: sdl2::render::WindowCanvas,
    events: sdl2::EventPump,
    mouse: sdl2::mouse::MouseUtil,
    held: HashSet<String>,
    buttons: HashSet<u32>,
    pads: Vec<SessionPad>,
    pub(super) options: GameOptions,
    overlay: Option<(Vec<u8>, u32, u32)>,
    pub hud: GameHud,
    pub embedded: bool,
    released: bool,
    menu_pad: Option<u32>,
    exit_pending: bool,
    menu_sample: Option<Instant>,
    wait_release: bool,
    cursor: bool,
    clipped: bool,
    status_until: Option<Instant>,
    fullscreen: bool,
    capture: bool,
    visible: bool,
}

impl Window {
    pub fn picture_rect(&self) -> sdl2::rect::Rect {
        picture_rect(self.canvas.logical_size(), self.layout)
    }

    pub fn rumble(&mut self, player: usize, low: u16, high: u16, duration: u32) {
        if duration > 0
            && (self.hud.rumble == 0 || !(self.options.background_pad || self.focused()))
        {
            return;
        }
        if let Some(pad) = self
            .pads
            .get_mut(player)
            .and_then(|slot| slot.device.pad.as_mut())
        {
            let _ = pad.set_rumble(
                motor(low, self.hud.rumble),
                motor(high, self.hud.rumble),
                duration,
            );
        }
    }

    pub fn new(options: GameOptions) -> Result<Self, String> {
        let sdl = super::controller::init()?;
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
            app: None,
            embedded: false,
            layout: PictureLayout::default(),
            picture_dirty: false,
            picture_visible: false,
            picture_drag: None,
            picture_buttons: None,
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
            hud: GameHud {
                rumble: if options.rumble { 100 } else { 0 },
                ..Default::default()
            },
            released: false,
            menu_pad: None,
            exit_pending: false,
            menu_sample: None,
            wait_release: false,
            clipped: false,
            cursor: true,
            overlay: None,
            status_until: None,
            options,
            visible: false,
        })
    }

    pub fn focused(&self) -> bool {
        if self.embedded {
            self.hud.focused
        } else {
            self.canvas.window().has_input_focus()
        }
    }

    #[cfg(all(feature = "libmpv", target_os = "linux"))]
    pub fn embed(&mut self, menu: Option<tauri::AppHandle>) {
        self.embedded = true;
        self.app = menu;
        // The SDL window stays hidden behind the GTK host. Gate input on the
        // actual player focus in poll(), including when the wall owns the menu.
        sdl2::hint::set("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1");
    }

    #[cfg(all(feature = "libmpv", target_os = "linux"))]
    pub(super) fn couch_pads(&self) -> impl Iterator<Item = (bool, bool, bool)> + '_ {
        self.pads.iter().map(|slot| {
            let Some(pad) = slot.device.pad.as_ref().filter(|pad| pad.attached()) else {
                return (false, false, false);
            };
            let pressed = super::controller::buttons(pad).into_iter().any(|b| b);
            (true, pressed, pad.button(sdl2::controller::Button::Guide))
        })
    }

    pub fn has_controller(&self) -> bool {
        self.pads.iter().any(|p| p.device.pad.is_some())
    }

    pub fn toggle_fullscreen(&mut self) -> Result<(), String> {
        if self.embedded {
            if let Some(main) = self
                .app
                .as_ref()
                .and_then(|app| app.get_webview_window("main"))
            {
                let _ = main.set_fullscreen(!main.is_fullscreen().unwrap_or(false));
            }
            return Ok(());
        }
        let mode = if self.canvas.window().fullscreen_state() == FullscreenType::Off {
            FullscreenType::Desktop
        } else {
            FullscreenType::Off
        };
        self.canvas.window_mut().set_fullscreen(mode)
    }

    pub fn show(&mut self) -> Result<(), String> {
        if !self.visible {
            if self.embedded {
                self.visible = true;
                return Ok(());
            }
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

    fn show_panel(&mut self, app: &tauri::AppHandle) {
        self.released = true;
        if self.embedded {
            return;
        }
        self.apply_capture();
        self.canvas.window_mut().minimize();
        if let Some(main) = app.get_webview_window("main") {
            let _ = main.unminimize();
            let _ = main.show();
            let _ = main.set_focus();
        }
    }

    pub(super) fn request_exit(&mut self) -> bool {
        let Some(app) = self.app.clone() else {
            return false;
        };
        self.exit_pending = true;
        self.show_panel(&app);
        let _ = app.emit("game:pad-menu", "exit");
        true
    }

    pub fn resume_game(&mut self) {
        if self.menu_pad.take().is_none() && !self.exit_pending && !self.released {
            return;
        }
        sdl2::hint::set(
            "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS",
            if self.options.background_pad {
                "1"
            } else {
                "0"
            },
        );
        self.exit_pending = false;
        self.wait_release = true;
        if self.embedded {
            self.released = false;
            sdl2::hint::set("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1");
            return;
        }
        self.canvas.window_mut().restore();
        self.canvas.window_mut().raise();
        self.released = false;
        self.apply_capture();
    }

    fn apply_capture(&mut self) {
        self.picture_drag = None;
        self.picture_dirty = true;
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
                } => {
                    self.release(&mut send);
                    if !self.request_exit() {
                        return Ok(false);
                    }
                }
                Event::Window {
                    win_event: WindowEvent::FocusLost,
                    ..
                } => {
                    self.picture_drag = None;
                    self.mouse.set_relative_mouse_mode(false);
                    self.release(&mut send);
                }
                Event::Window {
                    win_event: WindowEvent::FocusGained,
                    ..
                } => self.apply_capture(),
                Event::ControllerButtonDown {
                    which,
                    button: Button::Guide,
                    ..
                } if self.menu_pad == Some(which)
                    || (self.menu_pad.is_none() && self.focused()) =>
                {
                    if let Some(app) = self.app.clone() {
                        if self.menu_pad.is_none() {
                            self.release(&mut send);
                            // The SDL window loses focus to our own Tauri panel.
                            // Keep reading the pad, but suppress game input until resume.
                            sdl2::hint::set("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1");
                            self.menu_pad = Some(which);
                            self.show_panel(&app);
                        }
                        let _ = app.emit("game:pad-menu", "guide");
                    }
                }
                Event::KeyDown {
                    scancode: Some(sc),
                    keymod,
                    repeat: false,
                    ..
                } => {
                    let chord = keymod.intersects(Mod::LCTRLMOD | Mod::RCTRLMOD)
                        && keymod.intersects(Mod::LALTMOD | Mod::RALTMOD)
                        && keymod.intersects(Mod::LSHIFTMOD | Mod::RSHIFTMOD);
                    let binding = browser_key(sc)
                        .and_then(|code| self.options.shortcuts.get(&code))
                        .cloned();
                    let sc = if chord && !self.options.shortcuts.is_empty() {
                        match binding.as_deref() {
                            Some("exit") => S::Q,
                            Some("fullscreen") => S::X,
                            Some("stats") => S::S,
                            Some("minimize") => S::D,
                            Some("controls") => S::M,
                            Some("picker") => S::P,
                            Some("mixer") => S::A,
                            Some("broadcast") => S::B,
                            Some("pause") => S::Space,
                            Some("rewind") => S::Left,
                            Some("forward") => S::Right,
                            Some("next") => S::PageDown,
                            Some("previous") => S::PageUp,
                            Some("skip") => S::I,
                            Some("mute") => S::U,
                            Some("size") => S::V,
                            Some("close") => S::Backspace,
                            _ => sc,
                        }
                    } else {
                        sc
                    };
                    let chord = chord
                        && (self.options.shortcuts.is_empty()
                            || binding.is_some()
                            || matches!(sc, S::C | S::K | S::L));
                    if chord {
                        if let (Some(app), Some(action)) = (self.app.clone(), picture_action(sc)) {
                            if self.hud.locked && action == "size" {
                                continue;
                            }
                            if matches!(action, "picker" | "mixer" | "broadcast" | "controls") {
                                self.show_panel(&app);
                            }
                            let _ = app.emit("game:picture", action);
                            self.release(&mut send);
                            continue;
                        }
                    }
                    if chord && matches!(sc, S::Q | S::X | S::S | S::M | S::C | S::K | S::D | S::L)
                    {
                        self.release(&mut send);
                        match sc {
                            S::Q => {
                                if !self.request_exit() {
                                    return Ok(false);
                                }
                            }
                            S::M => self.released = !self.released,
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
                        if let Some((dx, dy)) = self.picture_drag {
                            let (w, h) = self.canvas.logical_size();
                            let rect = self.picture_rect();
                            self.layout.x =
                                ((x - dx) as f64 / (w - rect.width()).max(1) as f64).clamp(0., 1.);
                            self.layout.y =
                                ((y - dy) as f64 / (h - rect.height()).max(1) as f64).clamp(0., 1.);
                            self.picture_dirty = true;
                        }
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
                Event::MouseButtonDown {
                    mouse_btn, x, y, ..
                }
                | Event::MouseButtonUp {
                    mouse_btn, x, y, ..
                } => {
                    let pressed = matches!(event, Event::MouseButtonDown { .. });
                    if self.released {
                        if !pressed && self.picture_drag.take().is_some() {
                            self.save_picture();
                            continue;
                        }
                        if pressed && !self.hud.buttons[0].is_empty() {
                            if let Some(index) = self
                                .hud_buttons()
                                .iter()
                                .position(|rect| rect.contains_point((x, y)))
                            {
                                if index == 4 {
                                    self.request_exit();
                                } else if let Some(app) = self.app.clone() {
                                    self.show_panel(&app);
                                    let _ = app.emit(
                                        "game:picture",
                                        ["controls", "picker", "mixer", "broadcast"][index],
                                    );
                                }
                                continue;
                            }
                        }
                        if pressed && self.picture_visible {
                            let rect = self.picture_rect();
                            let bar = self.picture_bar();
                            if bar.contains_point((x, y)) {
                                let index =
                                    (x - bar.x()) as usize * BUTTONS.len() / bar.width() as usize;
                                if let Some(app) = &self.app {
                                    let _ = app.emit("game:picture", BUTTONS[index].0);
                                }
                                continue;
                            }
                            if rect.contains_point((x, y)) {
                                if self.hud.locked {
                                    continue;
                                }
                                self.picture_drag = Some((x - rect.x(), y - rect.y()));
                                continue;
                            }
                        }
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
                Event::MouseWheel { y, .. } if self.released && self.picture_visible => {
                    if self.hud.locked {
                        continue;
                    }
                    self.layout.size = (self.layout.size + f64::from(y) * 5.).clamp(50., 200.);
                    self.picture_dirty = true;
                    self.save_picture();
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
        if let Some(id) = self.menu_pad {
            if self
                .menu_sample
                .is_none_or(|t| t.elapsed() >= Duration::from_millis(32))
            {
                self.menu_sample = Some(Instant::now());
                let pad = self
                    .pads
                    .iter()
                    .filter_map(|slot| slot.device.pad.as_ref())
                    .find(|pad| pad.instance_id() == id && pad.attached());
                if let Some(app) = &self.app {
                    if let Some(pad) = pad {
                        let mut buttons = [false; 16];
                        for (index, key) in MENU_KEYS {
                            buttons[index] = pad.button(key);
                        }
                        let sticks = MENU_AXES.map(|axis| f64::from(pad.axis(axis)) / 32768.0);
                        let _ =
                            app.emit("game:pad-menu", json!({"buttons":buttons,"sticks":sticks}));
                    } else {
                        let _ = app.emit("game:pad-menu", "disconnected");
                        self.resume_game();
                    }
                }
            }
        }
        if self.wait_release {
            self.wait_release = self
                .pads
                .iter()
                .filter_map(|slot| slot.device.pad.as_ref())
                .any(|pad| {
                    MENU_KEYS.iter().any(|(_, key)| pad.button(*key))
                        || MENU_AXES
                            .iter()
                            .any(|axis| pad.axis(*axis).unsigned_abs() > 11500)
                });
        }
        let active = self.visible
            && !self.wait_release
            && self.menu_pad.is_none()
            && !self.released
            && (self.options.background_pad || self.focused());
        let mut assigned: HashSet<_> = self
            .pads
            .iter()
            .filter_map(|p| p.device.pad.as_ref().map(|g| g.instance_id()))
            .collect();
        for (index, pad) in self.pads.iter_mut().enumerate() {
            pad.poll(active, &self.options, &mut assigned, |event| {
                send_pad(index, event)
            });
        }
        Ok(true)
    }
    pub fn update_stats(&mut self, (w, h): (u32, u32), fps: f64, mbps: f64, lost: u64, loss: bool) {
        if self.embedded {
            return;
        }
        if loss && self.options.warnings {
            self.status_until = Some(Instant::now() + Duration::from_secs(3));
        }
        let warning = self.status_until.is_some_and(|t| t > Instant::now());
        self.overlay = None;
        if !self.options.stats && !warning {
            return;
        }
        if !self.hud.lines.is_empty() {
            if self.options.stats {
                self.overlay = Self::render_text(&format!("{w} × {h}   RTP −{lost}"), warning);
            }
            return;
        }
        let text = format!(
            "{w} × {h}   {fps:.0} FPS   {mbps:.1} Mbit/s   RTP −{lost}   {}",
            if self.options.pad_mouse && self.has_controller() {
                "Pad → Maus"
            } else if self.has_controller() {
                "Pad"
            } else {
                ""
            }
        );
        self.overlay = Self::render_text(&text, warning);
    }

    fn render_text(text: &str, warning: bool) -> Option<(Vec<u8>, u32, u32)> {
        #[cfg(windows)]
        {
            return streamarr_desktop_player::windows_overlay::render(text, warning);
        }
        #[cfg(target_os = "linux")]
        {
            use gtk::cairo::{Context, Format, ImageSurface};
            let Ok(mut surface) = ImageSurface::create(Format::ARgb32, 630, 42) else {
                return None;
            };
            let Ok(ctx) = Context::new(&surface) else {
                return None;
            };
            ctx.set_source_rgb(if warning { 0.51 } else { 0.04 }, 0.09, 0.12);
            let _ = ctx.paint();
            ctx.set_source_rgb(0.96, 0.99, 1.);
            ctx.set_font_size(20.);
            ctx.move_to(12., 28.);
            let _ = ctx.show_text(text);
            drop(ctx);
            if let Ok(data) = surface.data() {
                return Some((data.to_vec(), 630, 42));
            };
        }
        #[cfg(not(windows))]
        None
    }

    fn hud_buttons(&self) -> [sdl2::rect::Rect; 5] {
        let width = self.canvas.logical_size().0.saturating_sub(28).min(630);
        let y = if self.overlay.is_some() { 60 } else { 14 };
        std::array::from_fn(|i| {
            sdl2::rect::Rect::new(
                14 + (i as u32 * (width / 5)) as i32,
                y,
                (width / 5).saturating_sub(2),
                (width / 15).max(1),
            )
        })
    }
    pub fn expire_chat(&mut self) -> bool {
        let count = self.hud.chat.len();
        if count == 0 {
            return false;
        }
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis();
        self.hud
            .chat
            .retain(|line| u128::from(line.expires_at) > now);
        count != self.hud.chat.len()
    }
    pub fn reset_transport(&mut self) {
        for pad in &mut self.pads {
            pad.reset_transport();
        }
    }
    pub fn set_hud(&mut self, hud: GameHud) {
        if self.hud.listening != hud.listening {
            // Neutralize held buttons and sticks before accepting new input.
            self.wait_release = true;
        }
        self.options.pad_mouse = hud
            .input_profile
            .as_ref()
            .is_some_and(|input| input.pad_mouse);
        if self.embedded {
            if let Some(input) = hud.input_profile.as_ref() {
                self.options.relative = input.relative;
                self.options.mouse_speed = input.mouse_speed.clamp(0.1, 3.);
                self.options.deadzone = input.deadzone.clamp(0., 0.5);
                self.options.swap_face = input.swap_face;
            }
        }
        if hud.prompt && !self.hud.prompt {
            if let Some(app) = self.app.clone() {
                self.show_panel(&app);
            }
        }
        if hud.locked {
            self.picture_drag = None;
        }
        if (hud.rumble == 0 && self.hud.rumble > 0)
            || (!hud.focused && self.hud.focused && !self.options.background_pad)
        {
            for slot in &mut self.pads {
                if let Some(pad) = slot.device.pad.as_mut() {
                    let _ = pad.set_rumble(0, 0, 0);
                }
            }
        }
        self.hud = hud;
        self.picture_dirty = true;
    }

    // The local HUD is composited after the game and PiP. Cache textures across
    // frames so chat and status updates do not cause per-frame font rendering.
    pub fn draw_hud<'a>(
        &mut self,
        creator: &'a sdl2::render::TextureCreator<sdl2::video::WindowContext>,
        cache: &mut Vec<(String, sdl2::render::Texture<'a>)>,
    ) {
        use std::time::{SystemTime, UNIX_EPOCH};
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis() as u64;
        let (w, h) = self.canvas.logical_size();
        let width = 630.min(w.saturating_sub(28));
        let height = (width / 15).max(1);
        let mut y = if self.overlay.is_some() { 60 } else { 14 };
        let mut index = 0;
        let buttons = self.hud_buttons();
        let mut rows = |s: &str, top: u32, button: Option<sdl2::rect::Rect>| {
            if s.is_empty() || top + height > h {
                return;
            }
            if cache.get(index).is_none_or(|(t, _)| t != s) {
                let Some((bytes, tw, th)) = Self::render_text(s, false) else {
                    return;
                };
                let Ok(mut tex) = creator.create_texture_streaming(
                    sdl2::pixels::PixelFormatEnum::ARGB8888,
                    tw,
                    th,
                ) else {
                    return;
                };
                tex.set_blend_mode(sdl2::render::BlendMode::Blend);
                tex.set_alpha_mod(222);
                if tex.update(None, &bytes, 4 * tw as usize).is_err() {
                    return;
                }
                let item = (s.to_owned(), tex);
                if index == cache.len() {
                    cache.push(item);
                } else {
                    cache[index] = item;
                }
            }
            let _ = self.canvas.copy(
                &cache[index].1,
                button.map(|_| sdl2::rect::Rect::new(0, 0, 126, 42)),
                button.unwrap_or_else(|| sdl2::rect::Rect::new(14, top as i32, width, height)),
            );
            index += 1;
        };
        if self.released && !self.hud.buttons[0].is_empty() {
            for (label, rect) in self.hud.buttons.iter().zip(buttons) {
                rows(label, y, Some(rect));
            }
            y += height + 2;
        }
        if !self.hud.devices.is_empty() {
            rows(&self.hud.devices, y, None);
            y += height + 2;
        }
        if self.released || self.options.stats || self.hud.reconnecting {
            for line in &self.hud.lines {
                rows(line, y, None);
                y += height + 2;
            }
        }
        let mut bottom = h.saturating_sub(height + 14);
        for line in self.hud.chat.iter().rev().filter(|l| l.expires_at > now) {
            if bottom < y {
                break;
            }
            rows(&line.text, bottom, None);
            bottom = bottom.saturating_sub(height + 2);
        }
        cache.truncate(index);
    }
    fn save_picture(&self) {
        if let Some(app) = &self.app {
            let _ = app.emit("game:picture", self.layout);
        }
    }

    fn picture_bar(&self) -> sdl2::rect::Rect {
        let (w, h) = self.canvas.logical_size();
        let picture = self.picture_rect();
        let height = (h / 15).clamp(32, 96).min(w / 9);
        let width = height * BUTTONS.len() as u32;
        let x = (picture.center().x - width as i32 / 2).clamp(0, (w - width) as i32);
        let y = if picture.bottom() + height as i32 + 8 <= h as i32 {
            picture.bottom() + 8
        } else {
            (picture.y() - height as i32 - 8).max(0)
        };
        sdl2::rect::Rect::new(x, y, width, height)
    }

    pub fn draw_overlay(&mut self) {
        if self.released && self.picture_visible {
            if self.picture_buttons.is_none() {
                self.picture_buttons = render_buttons();
            }
            if let Some((bytes, w, h)) = self.picture_buttons.as_ref() {
                let creator = self.canvas.texture_creator();
                let rect = self.picture_bar();
                if let Ok(mut tex) = creator.create_texture_streaming(
                    sdl2::pixels::PixelFormatEnum::ARGB8888,
                    *w,
                    *h,
                ) {
                    tex.set_blend_mode(sdl2::render::BlendMode::Blend);
                    if tex.update(None, bytes, 4 * (*w as usize)).is_ok() {
                        let _ = self.canvas.copy(&tex, None, rect);
                    }
                };
            }
        }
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
use super::controller::AXES as MENU_AXES;
use sdl2::controller::{Axis, Button};
const MENU_KEYS: [(usize, Button); 8] = [
    (0, Button::A),
    (1, Button::B),
    (4, Button::LeftShoulder),
    (5, Button::RightShoulder),
    (12, Button::DPadUp),
    (13, Button::DPadDown),
    (14, Button::DPadLeft),
    (15, Button::DPadRight),
];

struct SessionPad {
    device: super::controller::Slot,
    buttons: [bool; 16],
    axes: [i16; 4],
    triggers: [Option<u8>; 2],
    mouse_buttons: [bool; 3],
    last_move: Instant,
}

impl SessionPad {
    fn reset_transport(&mut self) {
        self.buttons = [false; 16];
        self.axes = [0; 4];
        self.triggers = [None; 2];
        self.mouse_buttons = [false; 3];
    }
    fn new(sdl: &sdl2::Sdl) -> Self {
        Self {
            device: super::controller::Slot::new(sdl),
            buttons: [false; 16],
            axes: [0; 4],
            triggers: [Some(0); 2],
            mouse_buttons: [false; 3],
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
        self.device.scan(assigned);
        let mut buttons = [false; 16];
        let mut axes = [0; 4];
        let mut triggers = [0u8; 2];
        if let Some(pad) = self.device.pad.as_ref().filter(|_| focused) {
            buttons = super::controller::buttons(pad);
            if options.swap_face {
                buttons.swap(0, 1);
                buttons.swap(2, 3);
            }
            triggers = [Axis::TriggerLeft, Axis::TriggerRight]
                .map(|a| (i32::from(pad.axis(a).max(0)) * 255 / 32767) as u8);
            axes = MENU_AXES.map(|a| pad.axis(a));
        }
        let mouse_buttons = if options.pad_mouse {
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
        if options.pad_mouse {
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
            // Xbox Menu/Start always belongs to the game, including held presses.
            let start = buttons[9];
            buttons = [false; 16];
            buttons[9] = start;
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
                // Coordinator maps the digital edge to full pressure or zero.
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

    // SDL allows only one initializing thread at a time.
    use crate::commands::controller::SDL_TEST_LOCK;

    #[test]
    fn two_pads_keep_independent_slots_on_hotplug() {
        let _guard = SDL_TEST_LOCK.lock().unwrap();
        let sdl = sdl2::init().unwrap();
        let mut slots = [SessionPad::new(&sdl), SessionPad::new(&sdl)];
        let api = slots[0].device.api.take().unwrap();
        slots[1].device.api = None;
        let attach = || {
            let id = unsafe {
                sys::SDL_JoystickAttachVirtual(
                    sys::SDL_JoystickType::SDL_JOYSTICK_TYPE_GAMECONTROLLER,
                    6,
                    15,
                    0,
                )
            };
            assert!(id >= 0);
            let pad = api.open(id as u32).unwrap();
            let handle = unsafe { sys::SDL_JoystickFromInstanceID(pad.instance_id() as i32) };
            assert!(!handle.is_null());
            (id, pad, handle)
        };
        let poll = |p: &mut SessionPad| {
            api.update();
            let mut events = vec![];
            p.poll(
                true,
                &GameOptions::default(),
                &mut HashSet::new(),
                |event| {
                    events.push(event);
                    true
                },
            );
            events
        };
        let (first, a, ja) = attach();
        let (second, b, jb) = attach();
        slots[0].device.pad = Some(a);
        slots[1].device.pad = Some(b);
        unsafe {
            assert_eq!(
                sys::SDL_JoystickSetVirtualButton(ja, Button::A as i32, 1),
                0
            );
            assert_eq!(
                sys::SDL_JoystickSetVirtualButton(jb, Button::B as i32, 1),
                0
            );
        }
        assert!(poll(&mut slots[0])
            .iter()
            .any(|e| e["index"] == 0 && e["pressed"] == true));
        assert!(poll(&mut slots[1])
            .iter()
            .any(|e| e["index"] == 1 && e["pressed"] == true));
        assert_eq!(unsafe { sys::SDL_JoystickDetachVirtual(second) }, 0);
        assert!(poll(&mut slots[1])
            .iter()
            .any(|e| e["index"] == 1 && e["pressed"] == false));
        assert!(poll(&mut slots[0]).is_empty());
        let (third, c, jc) = attach();
        slots[1].device.pad = Some(c);
        assert_eq!(
            unsafe { sys::SDL_JoystickSetVirtualButton(jc, Button::X as i32, 1) },
            0
        );
        assert!(poll(&mut slots[1])
            .iter()
            .any(|e| e["index"] == 2 && e["pressed"] == true));
        assert_eq!(unsafe { sys::SDL_JoystickDetachVirtual(third) }, 0);
        assert_eq!(unsafe { sys::SDL_JoystickDetachVirtual(first) }, 0);
    }
    #[test]
    fn virtual_xbox_stick_shoulder_and_trigger_are_independent() {
        let _guard = SDL_TEST_LOCK.lock().unwrap();
        let sdl = sdl2::init().unwrap();
        let mut session = SessionPad::new(&sdl);
        // Keep real controllers out of this test, including after hot unplug.
        let api = session.device.api.take().unwrap();
        let kind = sys::SDL_JoystickType::SDL_JOYSTICK_TYPE_GAMECONTROLLER;
        // SAFETY: SDL is initialized on this thread. The virtual device has
        // all six standard axes and the first fifteen controller buttons.
        let index = unsafe { sys::SDL_JoystickAttachVirtual(kind, 6, 15, 0) };
        assert!(index >= 0, "{}", sdl2::get_error());
        let pad = api.open(index as u32).unwrap();
        // SAFETY: session owns the open pad until after the final write.
        let joystick = unsafe { sys::SDL_JoystickFromInstanceID(pad.instance_id() as i32) };
        assert!(!joystick.is_null());
        session.device.pad = Some(pad);
        let poll = |session: &mut SessionPad| {
            api.update();
            let mut messages = Vec::new();
            session.poll(true, &GameOptions::default(), &mut HashSet::new(), |m| {
                messages.push(m);
                true
            });
            messages
        };
        // A legacy profile enabled the old hold gesture, never mouse mode itself.
        let mut options: GameOptions = serde_json::from_value(json!({"padMouse":true})).unwrap();
        assert!(!options.pad_mouse);
        for mouse in [false, true] {
            options.pad_mouse = mouse;
            for pressed in [true, false] {
                // SAFETY: Start is one of the virtual buttons allocated above.
                assert_eq!(
                    unsafe {
                        sys::SDL_JoystickSetVirtualButton(
                            joystick,
                            Button::Start as i32,
                            pressed as u8,
                        )
                    },
                    0
                );
                api.update();
                let mut events = Vec::new();
                session.poll(true, &options, &mut HashSet::new(), |m| {
                    events.push(m);
                    true
                });
                assert!(
                    events.contains(&json!({"type":"gamepadbutton","index":9,"pressed":pressed}))
                );
                session.poll(true, &options, &mut HashSet::new(), |_| {
                    panic!("duplicate edge")
                });
            }
        }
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

        for _ in 0..10 {
            let mut lost = Vec::new();
            session.poll(false, &GameOptions::default(), &mut HashSet::new(), |m| {
                lost.push(m);
                true
            });
            assert_eq!(lost.len(), 4);
            assert_eq!(poll(&mut session).len(), 4);
            session.reset_transport();
            let resent = poll(&mut session);
            assert!(resent.contains(&json!({"type":"gamepadaxis","stick":1,"axis":0,"value":1.0})));
            assert!(resent.contains(pressure));
            assert!(poll(&mut session).is_empty());
        }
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

const BUTTONS: [(&str, &str); 9] = [
    ("previous", "|◀"),
    ("rewind", "−10"),
    ("pause", "▶Ⅱ"),
    ("forward", "+10"),
    ("next", "▶|"),
    ("skip", "↷"),
    ("mute", "♪"),
    ("size", "↗"),
    ("close", "×"),
];

#[cfg(target_os = "linux")]
fn render_buttons() -> Option<(Vec<u8>, u32, u32)> {
    use gtk::cairo::{Context, Format, ImageSurface};
    let width = 64 * BUTTONS.len() as i32;
    let mut surface = ImageSurface::create(Format::ARgb32, width, 64).ok()?;
    let ctx = Context::new(&surface).ok()?;
    ctx.set_source_rgba(0.05, 0.10, 0.17, 0.95);
    let pi = std::f64::consts::PI;
    ctx.arc(32., 32., 31., pi / 2., 1.5 * pi);
    ctx.arc(width as f64 - 32., 32., 31., -pi / 2., pi / 2.);
    ctx.close_path();
    ctx.fill_preserve().ok()?;
    ctx.set_source_rgba(1., 1., 1., 0.35);
    ctx.stroke().ok()?;
    ctx.set_font_size(23.);
    for (i, (action, label)) in BUTTONS.iter().enumerate() {
        let x = i as f64 * 64. + 32.;
        if *action == "pause" {
            ctx.set_source_rgb(0.08, 0.41, 0.75);
            ctx.arc(x, 32., 27., 0., 2. * pi);
            ctx.fill().ok()?;
        }
        ctx.set_source_rgb(1., 1., 1.);
        let ext = ctx.text_extents(label).ok()?;
        ctx.move_to(
            x - ext.width() / 2. - ext.x_bearing(),
            32. - ext.height() / 2. - ext.y_bearing(),
        );
        ctx.show_text(label).ok()?;
    }
    drop(ctx);
    let pixels = surface.data().ok()?.to_vec();
    Some((pixels, width as u32, 64))
}

#[cfg(not(target_os = "linux"))]
fn render_buttons() -> Option<(Vec<u8>, u32, u32)> {
    None
}

fn motor(value: u16, percent: u8) -> u16 {
    (u32::from(value) * u32::from(percent.min(100)) / 100) as u16
}

fn picture_action(scan: S) -> Option<&'static str> {
    Some(match scan {
        S::P => "picker",
        S::B => "broadcast",
        S::A => "mixer",
        S::M => "controls",
        S::Space => "pause",
        S::Left => "rewind",
        S::Right => "forward",
        S::PageDown => "next",
        S::PageUp => "previous",
        S::I => "skip",
        S::U => "mute",
        S::V => "size",
        S::Backspace => "close",
        _ => return None,
    })
}

pub(super) fn picture_rect((w, h): (u32, u32), layout: PictureLayout) -> sdl2::rect::Rect {
    if layout.split {
        let left = w / 2;
        let width = (w - left).min((h as f64 * 16. / 9.).round() as u32);
        let height = (width as f64 * 9. / 16.).round() as u32;
        return sdl2::rect::Rect::new(
            (left + (w - left - width) / 2) as i32,
            ((h - height) / 2) as i32,
            width,
            height,
        );
    }
    let width = (w as f64 * 0.25 * layout.size.clamp(50., 200.) / 100.).min(h as f64 * 16. / 9.);
    let height = width * 9. / 16.;
    sdl2::rect::Rect::new(
        ((w as f64 - width) * layout.x.clamp(0., 1.)).round() as i32,
        ((h as f64 - height) * layout.y.clamp(0., 1.)).round() as i32,
        width.round() as u32,
        height.round() as u32,
    )
}

#[cfg(test)]
mod picture_tests {
    use super::*;
    #[test]
    #[ignore = "requires an SDL display with an accelerated renderer (Xvfb with Mesa works)"]
    fn native_hud_renders_and_hides_on_capture() {
        let mut window = Window::new(GameOptions::default()).unwrap();
        window.canvas.set_logical_size(1280, 720).unwrap();
        window.canvas.set_draw_color(sdl2::pixels::Color::BLUE);
        let creator = window.canvas.texture_creator();
        let mut cache = Vec::new();
        window.set_hud(GameHud {
            lines: vec!["Game".to_owned()],
            buttons: ["Menü", "Medien", "Ton", "Broadcast", "Verlassen"].map(String::from),
            chat: vec![super::super::game::ChatLine {
                text: "Test".into(),
                expires_at: u64::MAX,
            }],
            ..Default::default()
        });
        window.released = true;
        window.canvas.clear();
        window.draw_hud(&creator, &mut cache);
        assert_eq!(cache.len(), 7);
        let pixels = window
            .canvas
            .read_pixels(None, sdl2::pixels::PixelFormatEnum::RGB24)
            .unwrap();
        for button in window.hud_buttons() {
            let at = (button.center().y * 1280 + button.center().x) as usize * 3;
            assert_ne!(&pixels[at..at + 3], &[0, 0, 255]);
        }
        window.released = false;
        window.canvas.clear();
        window.draw_hud(&creator, &mut cache);
        assert_eq!(cache.len(), 1);
        assert_eq!(cache[0].0, "Test");
        window.hud.chat[0].expires_at = 0;
        assert!(window.expire_chat());
        window.draw_hud(&creator, &mut cache);
        assert!(cache.is_empty());
        window.hud.reconnecting = true;
        window.draw_hud(&creator, &mut cache);
        assert_eq!(cache[0].0, "Game");
    }
    #[test]
    fn desktop_shortcuts_and_rumble() {
        assert_eq!(picture_action(S::B), Some("broadcast"));
        assert_eq!(picture_action(S::A), Some("mixer"));
        assert_eq!(picture_action(S::M), Some("controls"));
        assert_eq!(motor(u16::MAX, 0), 0);
        assert_eq!(motor(u16::MAX, 50), 32767);
        assert_eq!(motor(u16::MAX, 100), u16::MAX);
    }
    #[test]
    fn split_picture_uses_right_half_and_keeps_video_aspect() {
        let layout = PictureLayout {
            split: true,
            ..Default::default()
        };
        for (w, h) in [
            (5120, 1440),
            (3840, 1080),
            (1920, 1080),
            (5121, 1440),
            (7680, 1440),
        ] {
            let rect = picture_rect((w, h), layout);
            assert!(rect.x() >= (w / 2) as i32 && rect.right() <= w as i32);
            assert!((rect.width() as f64 / rect.height() as f64 - 16. / 9.).abs() < 0.01);
            assert_eq!(rect.y(), ((h - rect.height()) / 2) as i32);
        }
        assert_eq!(
            picture_rect((5120, 1440), layout),
            sdl2::rect::Rect::new(2560, 0, 2560, 1440)
        );
        assert_eq!(layout.render_units([5120, 1440]), 160);
        assert_eq!(layout.render_units([1920, 1080]), 60);
        assert_eq!(PictureLayout::default().render_units([5120, 1440]), 40);
    }

    #[test]
    fn picture_fits_ultrawide_and_portrait() {
        for (w, h) in [(5120, 1440), (900, 1600), (320, 180)] {
            let rect = picture_rect(
                (w, h),
                PictureLayout {
                    x: 2.,
                    y: 1.,
                    size: 200.,
                    ..Default::default()
                },
            );
            assert_eq!(rect.right(), w as i32);
            assert_eq!(rect.bottom(), h as i32);
            assert!((rect.width() as f64 / rect.height() as f64 - 16. / 9.).abs() < 0.02);
        }
    }

    #[cfg(feature = "libmpv")]
    #[test]
    fn picture_decodes_above_game_in_sdl() {
        use sdl2::pixels::PixelFormatEnum;
        use streamarr_desktop_player::libmpv::{InProcessPlayer, Libmpv, MpvRenderContext};
        let mpv = std::sync::Arc::new(Libmpv::create().unwrap());
        let player = InProcessPlayer::prepare(mpv.clone(), &Default::default()).unwrap();
        let renderer = MpvRenderContext::software(&mpv).unwrap();
        player
            .load("av://lavfi:color=c=red:size=320x180:rate=10")
            .unwrap();
        let (w, h) = super::super::game::PICTURE_SIZE;
        let deadline = Instant::now() + Duration::from_secs(8);
        let frame = loop {
            assert!(Instant::now() < deadline, "no red frame");
            if renderer.needs_update() {
                let frame = renderer.render_bgr0(w, h).unwrap();
                if frame[(w * h * 2 + 2 * w + 2) as usize] > 160 {
                    break frame;
                }
            }
            player.next_event(Duration::from_millis(8));
        };
        let mut canvas = sdl2::surface::Surface::new(800, 450, PixelFormatEnum::RGB888)
            .unwrap()
            .into_canvas()
            .unwrap();
        canvas.set_draw_color(sdl2::pixels::Color::BLUE);
        canvas.clear();
        let creator = canvas.texture_creator();
        let mut texture = creator
            .create_texture_streaming(PixelFormatEnum::RGB888, w, h)
            .unwrap();
        texture.update(None, &frame, w as usize * 4).unwrap();
        let rect = picture_rect((800, 450), PictureLayout::default());
        canvas.copy(&texture, None, rect).unwrap();
        let pixels = canvas.read_pixels(None, PixelFormatEnum::RGB24).unwrap();
        assert_eq!(&pixels[..3], &[0, 0, 255]);
        let center = (rect.center().y * 800 + rect.center().x) as usize * 3;
        assert!(pixels[center] > 160 && pixels[center + 2] < 60);
        player.stop().unwrap();
    }
}
