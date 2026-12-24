//! Read power information outside the render loop. No device identifiers cross IPC.
use std::{
    path::Path,
    time::{Duration, Instant},
};
use streamarr_desktop_player::toolbar::LiveStats;

#[derive(Default, Copy, Clone)]
struct Power {
    battery: Option<u8>,
    controller: Option<u8>,
    charging: bool,
    remaining: Option<u64>,
    minutes: Option<u32>,
    saving: bool,
}

fn read(path: &Path, name: &str) -> String {
    std::fs::read_to_string(path.join(name))
        .unwrap_or_default()
        .trim()
        .to_owned()
}

fn sample(root: &Path) -> Power {
    let mut p = Power::default();
    let mut plugged = false;
    for entry in std::fs::read_dir(root).into_iter().flatten().flatten() {
        let path = entry.path();
        if read(&path, "type") != "Battery" {
            plugged |= read(&path, "online") == "1" && read(&path, "scope") != "Device";
            continue;
        }
        let Some(cap) = read(&path, "capacity")
            .parse::<u8>()
            .ok()
            .filter(|v| *v <= 100)
        else {
            continue;
        };
        let name = entry.file_name().to_string_lossy().to_lowercase();
        if name.starts_with("bat") && read(&path, "scope") != "Device" {
            p.battery = Some(cap);
            p.charging = matches!(read(&path, "status").as_str(), "Charging" | "Full");
            for (level, rate) in [("energy_now", "power_now"), ("charge_now", "current_now")] {
                if let Ok(value) = read(&path, level).parse::<u64>() {
                    p.remaining = Some(value);
                    if let Ok(draw) = read(&path, rate).parse::<u64>() {
                        p.minutes = value
                            .saturating_mul(60)
                            .checked_div(draw)
                            .filter(|m| *m < 1440)
                            .map(|m| m as u32);
                    }
                    break;
                }
            }
        } else {
            let mut description = format!("{} {}", name, read(&path, "model_name"));
            if let Ok(inputs) = std::fs::read_dir(path.join("device/input")) {
                for input in inputs.flatten() {
                    description.push_str(&read(&input.path(), "name"));
                }
            }
            if [
                "xbox",
                "xpad",
                "gamepad",
                "dualshock",
                "dualsense",
                "wireless controller",
                "x-box",
                "gip-gamepad",
            ]
            .iter()
            .any(|key| description.to_lowercase().contains(key))
            {
                p.controller = Some(p.controller.map_or(cap, |old| old.min(cap)));
            }
        }
    }
    p.charging |= plugged;
    p
}

pub(super) fn power(stats: &mut LiveStats) {
    use std::sync::Mutex;
    static LAST: Mutex<Option<(Instant, Power)>> = Mutex::new(None);
    let mut guard = LAST.lock().unwrap();
    let (_, p) = *guard.get_or_insert_with(|| {
        let mut p = sample(Path::new("/sys/class/power_supply"));
        p.saving = matches!(
            read(Path::new("/sys/firmware/acpi"), "platform_profile").as_str(),
            "low-power" | "quiet"
        );
        (Instant::now(), p)
    });
    stats.battery = p.battery;
    stats.charging = p.charging;
    stats.controller_battery = p.controller;
    stats.battery_remaining = p.remaining;
    stats.battery_minutes = if p.charging { None } else { p.minutes };
    stats.power_save = p.saving;
    if guard.as_ref().unwrap().0.elapsed() >= Duration::from_secs(3) {
        *guard = None
    }
}

#[test]
fn separates_controller_from_keyboard_and_estimates_runtime() {
    let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
    for (name, model, capacity) in [
        ("BAT0", "laptop", "73"),
        ("hid-1", "Xbox Wireless Controller", "41"),
        ("hid-2", "keyboard", "11"),
    ] {
        let path = root.join(name);
        std::fs::create_dir_all(&path).unwrap();
        for (k, v) in [
            ("type", "Battery"),
            ("model_name", model),
            ("capacity", capacity),
        ] {
            std::fs::write(path.join(k), v).unwrap();
        }
    }
    std::fs::write(root.join("BAT0/energy_now"), "45000000").unwrap();
    std::fs::write(root.join("BAT0/power_now"), "15000000").unwrap();
    let p = sample(&root);
    assert_eq!(
        (p.battery, p.controller, p.minutes, p.charging),
        (Some(73), Some(41), Some(180), false)
    );
    std::fs::create_dir(root.join("AC")).unwrap();
    std::fs::write(root.join("AC/online"), "1").unwrap();
    assert!(sample(&root).charging);
    std::fs::remove_dir_all(root).unwrap();
}

// One explicit measurement, based on a 16×9 thumbnail of the game before PiP composition.
#[cfg(any(
    test,
    all(feature = "libmpv", feature = "gamestream", target_os = "linux")
))]
#[derive(Default)]
pub(super) struct Probe {
    start: Option<Instant>,
    sent: Option<Instant>,
    previous: Option<[u8; 16 * 9 * 4]>,
    stable: u8,
    onset: Option<Instant>,
    threshold: Option<Instant>,
    samples: u32,
    result: Option<u32>,
}
#[cfg(any(
    test,
    all(feature = "libmpv", feature = "gamestream", target_os = "linux")
))]
impl Probe {
    pub fn arm(&mut self, now: Instant) {
        *self = Self {
            start: Some(now),
            ..Self::default()
        }
    }
    pub fn input(&mut self, now: Instant) {
        if self.stable >= 4 && self.sent.is_none() && self.active(now) {
            self.sent = Some(now);
            log::info!("Spiel-Latenz: Messung gestartet");
        }
    }
    pub fn active(&self, now: Instant) -> bool {
        self.result.is_none()
            && self
                .start
                .is_some_and(|t| now.duration_since(t) < Duration::from_secs(10))
            && self
                .sent
                .is_none_or(|t| now.duration_since(t) < Duration::from_millis(750))
    }
    pub fn frame(&mut self, now: Instant, pixels: [u8; 16 * 9 * 4]) {
        if !self.active(now) {
            return;
        }
        if let Some(previous) = &self.previous {
            let changed = pixels
                .as_chunks::<4>()
                .0
                .iter()
                .zip(previous.as_chunks::<4>().0)
                .filter(|(a, b)| a[..3].iter().zip(&b[..3]).any(|(x, y)| x.abs_diff(*y) > 14))
                .count();
            if let Some(sent) = self.sent {
                // Compare against the last stable game frame. Track the first
                // visible change, but require a second distinct frame and
                // significant motion within 100 ms to rule out flicker.
                self.samples += 1;
                if changed >= 15 && self.threshold.is_none() {
                    self.threshold = Some(now);
                }
                if changed <= 5 {
                    self.onset = None;
                    self.threshold = None;
                } else if let Some(onset) = self.onset {
                    if now.duration_since(onset) > Duration::from_millis(100) {
                        self.onset = Some(now);
                        self.threshold = (changed >= 15).then_some(now);
                    } else if let Some(threshold) = self.threshold {
                        let ms = onset.duration_since(sent).as_millis().max(1) as u32;
                        self.result = Some(ms);
                        log::info!("Spiel-Latenz: Beginn {ms} ms, Schwelle {} ms, bestätigt nach {} ms, {} Spielbilder",threshold.duration_since(sent).as_millis(),now.duration_since(sent).as_millis(),self.samples);
                        self.previous = None;
                    }
                } else {
                    self.onset = Some(now);
                }
                return;
            }
            self.stable = if changed <= 5 {
                self.stable.saturating_add(1)
            } else {
                0
            };
        }
        self.previous = Some(pixels);
    }
    pub fn status(&self, now: Instant) -> (u8, Option<u32>) {
        (
            if self.start.is_none() {
                0
            } else if !self.active(now) {
                4
            } else if self.sent.is_some() {
                3
            } else if self.stable >= 4 {
                2
            } else {
                1
            },
            self.result,
        )
    }
}
#[test]
fn measures_only_after_stable_frames_and_input() {
    let t = Instant::now();
    let mut probe = Probe::default();
    probe.arm(t);
    probe.input(t);
    for _ in 0..5 {
        probe.frame(t, [0; 16 * 9 * 4]);
    }
    assert_eq!(probe.status(t), (2, None));
    probe.input(t);
    probe.frame(t, [0; 16 * 9 * 4]);
    probe.frame(t + Duration::from_millis(48), [40; 16 * 9 * 4]);
    assert_eq!(probe.status(t).1, None);
    probe.frame(t + Duration::from_millis(65), [60; 16 * 9 * 4]);
    assert_eq!(probe.status(t).1, Some(48));
    probe.arm(t);
    assert_eq!(probe.status(t + Duration::from_secs(11)), (4, None));
}

#[test]
fn rejects_one_frame_flash_and_dates_gradual_motion_from_onset() {
    let t = Instant::now();
    let mut probe = Probe::default();
    probe.arm(t);
    for _ in 0..5 {
        probe.frame(t, [0; 576]);
    }
    probe.input(t);
    let mut small = [0; 576];
    small[..8 * 4].fill(42);
    probe.frame(t + Duration::from_millis(16), [80; 576]);
    probe.frame(t + Duration::from_millis(32), [0; 576]);
    assert_eq!(probe.status(t).1, None);
    probe.frame(t + Duration::from_millis(50), small);
    probe.frame(t + Duration::from_millis(66), [40; 576]);
    assert_eq!(probe.status(t).1, Some(50));
}
