//! SDL owns one event pump. Menu and game use the same device slots on
//! their respective threads, with an explicit handoff before starting video.
use sdl2::controller::{Axis, Button, GameController};
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

pub(super) fn init() -> Result<sdl2::Sdl, String> {
    // Container namespaces can see /dev/input without host udev notifications.
    #[cfg(target_os = "linux")]
    if (std::path::Path::new("/run/.containerenv").exists()
        || std::path::Path::new("/.dockerenv").exists())
        && std::env::var_os("SDL_JOYSTICK_DISABLE_UDEV").is_none()
    {
        sdl2::hint::set("SDL_JOYSTICK_DISABLE_UDEV", "1");
    }
    sdl2::init()
}

pub(super) struct Slot {
    pub api: Option<sdl2::GameControllerSubsystem>,
    pub pad: Option<GameController>,
    last_scan: Option<Instant>,
}

impl Slot {
    pub fn new(sdl: &sdl2::Sdl) -> Self {
        Self {
            api: sdl
                .game_controller()
                .map_err(|e| log::warn!("SDL Controller: {e}"))
                .ok(),
            pad: None,
            last_scan: None,
        }
    }

    pub fn scan(&mut self, assigned: &mut HashSet<u32>) {
        if self.pad.as_ref().is_some_and(|p| !p.attached()) {
            self.pad = None;
            self.last_scan = None;
        }
        if self.pad.is_none() && self.last_scan.is_none_or(|t| t.elapsed().as_millis() > 500) {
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
    }
}

pub(super) const AXES: [Axis; 4] = [Axis::LeftX, Axis::LeftY, Axis::RightX, Axis::RightY];

fn index(key: Button) -> Option<usize> {
    use Button::*;
    Some(match key {
        A => 0,
        B => 1,
        X => 2,
        Y => 3,
        LeftShoulder => 4,
        RightShoulder => 5,
        Back => 8,
        Start => 9,
        LeftStick => 10,
        RightStick => 11,
        DPadUp => 12,
        DPadDown => 13,
        DPadLeft => 14,
        DPadRight => 15,
        _ => return None,
    })
}

pub(super) fn buttons(pad: &GameController) -> [bool; 16] {
    use Button::*;
    let mut result = [false; 16];
    for key in [
        A,
        B,
        X,
        Y,
        LeftShoulder,
        RightShoulder,
        Back,
        Start,
        LeftStick,
        RightStick,
        DPadUp,
        DPadDown,
        DPadLeft,
        DPadRight,
    ] {
        if let Some(i) = index(key) {
            result[i] = pad.button(key);
        }
    }
    result
}

struct Menu {
    events: sdl2::EventPump,
    slots: Vec<Slot>,
}

thread_local! {
    static MENU: RefCell<Option<Menu>> = const { RefCell::new(None) };
}
static PLAYING: AtomicBool = AtomicBool::new(false);

#[cfg(feature = "gamestream")]
pub(super) struct GameLease(());
#[cfg(feature = "gamestream")]
impl GameLease {
    fn take_menu() -> Result<Self, String> {
        PLAYING
            .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
            .map(|_| {
                MENU.with(|m| m.replace(None));
                Self(())
            })
            .map_err(|_| "Controller bereits im Spiel aktiv".to_owned())
    }
    pub async fn acquire(app: &tauri::AppHandle) -> Result<Self, String> {
        let (tx, rx) = tokio::sync::oneshot::channel();
        app.run_on_main_thread(move || {
            let lease = Self::take_menu();
            let _ = tx.send(lease);
        })
        .map_err(|e| e.to_string())?;
        rx.await.map_err(|e| e.to_string())?
    }
}
#[cfg(feature = "gamestream")]
impl Drop for GameLease {
    fn drop(&mut self) {
        PLAYING.store(false, Ordering::Release);
    }
}

#[derive(serde::Serialize)]
pub struct Sample {
    mapping: &'static str,
    index: u32,
    buttons: [bool; 16],
    axes: [f64; 4],
    triggers: [f64; 2],
}

fn trigger_value(axis: i16) -> f64 {
    f64::from(axis.max(0)) / f64::from(i16::MAX)
}

impl Menu {
    fn open() -> Result<Self, String> {
        let sdl = init()?;
        sdl2::hint::set("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1");
        Ok(Self {
            events: sdl.event_pump()?,
            slots: (0..4).map(|_| Slot::new(&sdl)).collect(),
        })
    }
    fn sample(&mut self) -> Vec<Sample> {
        let mut taps: HashMap<u32, [bool; 16]> = HashMap::new();
        // Preserve taps shorter than the interval between UI polls.
        for event in self.events.poll_iter() {
            if let sdl2::event::Event::ControllerButtonDown { which, button, .. } = event {
                if let Some(i) = index(button) {
                    taps.entry(which).or_default()[i] = true;
                }
            }
        }
        let mut assigned = self
            .slots
            .iter()
            .filter_map(|s| s.pad.as_ref().map(GameController::instance_id))
            .collect();
        self.slots
            .iter_mut()
            .filter_map(|slot| {
                slot.scan(&mut assigned);
                let pad = slot.pad.as_ref()?;
                let index = pad.instance_id();
                let mut buttons = buttons(pad);
                if let Some(tap) = taps.get(&index) {
                    for (held, down) in buttons.iter_mut().zip(tap) {
                        *held |= *down;
                    }
                }
                Some(Sample {
                    mapping: "standard",
                    index,
                    buttons,
                    axes: AXES.map(|axis| f64::from(pad.axis(axis)) / 32768.),
                    // SDL reports these as unipolar axes. Keep the game input path separate.
                    triggers: [Axis::TriggerLeft, Axis::TriggerRight]
                        .map(|axis| trigger_value(pad.axis(axis))),
                })
            })
            .collect()
    }
}

// Synchronous Tauri commands run on the window thread, just like the handoff.
#[tauri::command]
pub fn couch_pads() -> Result<Vec<Sample>, String> {
    if PLAYING.load(Ordering::Acquire) {
        return Ok(Vec::new());
    }
    MENU.with(|state| {
        let mut menu = state.borrow_mut();
        if menu.is_none() {
            *menu = Some(Menu::open()?);
        }
        Ok(menu.as_mut().unwrap().sample())
    })
}

#[cfg(all(test, feature = "gamestream"))]
pub(super) static SDL_TEST_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

#[cfg(all(test, feature = "gamestream"))]
#[test]
fn transfer_menu_to_game_and_back() {
    let _guard = SDL_TEST_LOCK.lock().unwrap();
    couch_pads().unwrap();
    let lease = GameLease::take_menu().unwrap();
    assert!(GameLease::take_menu().is_err());
    assert!(MENU.with(|m| m.borrow().is_none()));
    std::thread::spawn(move || {
        let _lease = lease;
        let sdl = init().unwrap();
        let _events = sdl.event_pump().unwrap();
        let _pad = Slot::new(&sdl);
        assert!(couch_pads().unwrap().is_empty());
    })
    .join()
    .unwrap();
    couch_pads().unwrap();
    assert!(MENU.with(|m| m.replace(None).is_some()));
}

#[test]
fn normalize_menu_triggers() {
    assert_eq!(trigger_value(i16::MIN), 0.);
    assert_eq!(trigger_value(0), 0.);
    assert!((trigger_value(16384) - 0.5).abs() < 0.0001);
    assert_eq!(trigger_value(i16::MAX), 1.);
}
