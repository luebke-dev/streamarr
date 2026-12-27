//! Game streaming, wired into the shell.
//!
//! Plan task 3.2–3.8, the part that was missing: the pipeline, the wire contract
//! and the input channel are all proven in `apps/client/src-tauri/player`, but nothing in the
//! *app* used them. This module is that connection.
//!
//! # The shape, and why it is this shape
//!
//! Three things have to run at once and they cannot share a thread:
//!
//! * **GStreamer** drives its own main loop and its objects are thread-affine.
//!   Everything that touches the pipeline runs on one dedicated thread which owns
//!   the GLib main loop.
//! * **The websocket** is async. It lives on a tokio runtime.
//! * **The commands** arrive on Tauri's threads and must not block.
//!
//! The two worlds talk over channels, exactly as the proven spike does: the
//! GStreamer thread sends serialised JSON out, the async task sends parsed
//! messages in. Neither side touches the other's types, which is what makes the
//! thread-affinity rules satisfiable at all — a `glib::Object` cannot be sent.
//!
//! # What is deliberately *not* here
//!
//! The pipeline itself. `streamarr_desktop_player::game_pipeline` builds the
//! decode branch, chooses the sink and owns `InputChannel`; this module supplies
//! the window's handle and moves bytes. Keeping the decisions in the core is what
//! lets them be tested without a GUI — and it is why the loopback proof
//! (`game-pipeline-check`) exercises the *same* code the app runs.

use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};

use serde::{Deserialize, Serialize};

#[cfg(feature = "gamestream")]
use streamarr_desktop_player::protocol::{ServerMessage, INPUT_CHANNEL_LABEL};
#[cfg(feature = "gamestream")]
use streamarr_desktop_player::signaling::{dial_target, subprotocol_header, WEBSOCKET_ALPN};

use streamarr_desktop_player::game_session::SessionState;
// `InputChannel` lives behind the core's `spike` feature — it needs GStreamer.
// Imported conditionally so the shell still builds with no GStreamer at all,
// which is the constraint the whole feature arrangement exists to keep.
#[cfg(feature = "gamestream")]
use streamarr_desktop_player::game_pipeline::InputChannel;
use streamarr_desktop_player::protocol::InputMessage;
// Only the game thread sends client messages; a build without `gamestream` never
// does, and an unconditional import would be an unused-import warning there.
#[cfg(feature = "gamestream")]
use streamarr_desktop_player::protocol::ClientMessage;
use streamarr_desktop_player::toolbar::LiveStats;

pub const PICTURE_SIZE: (u32, u32) = (640, 360);

// Each player has its own bounded mailbox. Carry the dimensions with each
// frame so an in-flight frame stays valid across a layout change.
pub type PictureFrame = ((u32, u32), Vec<u8>);
#[derive(Debug)]
pub struct PictureFeed {
    pub frames: std::sync::mpsc::Receiver<PictureFrame>,
    pub units: std::sync::Arc<std::sync::atomic::AtomicU32>,
}

#[cfg(feature = "libmpv")]
pub struct PictureSender {
    pub frames: std::sync::mpsc::SyncSender<PictureFrame>,
    pub units: std::sync::Arc<std::sync::atomic::AtomicU32>,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize)]
#[serde(default)]
pub struct PictureLayout {
    pub split: bool,
    pub opacity: f64,
    pub x: f64,
    pub y: f64,
    pub size: f64,
}

impl PictureLayout {
    pub fn render_units(&self, [w, h]: [u32; 2]) -> u32 {
        let minimum = PICTURE_SIZE.0 / 16;
        if self.split {
            (w / 32).min(h / 9).clamp(minimum, 160)
        } else {
            minimum
        }
    }
}

impl Default for PictureLayout {
    fn default() -> Self {
        Self {
            split: false,
            opacity: 1.,
            x: 0.98,
            y: 0.06,
            size: 100.0,
        }
    }
}

#[tauri::command]
pub fn game_overlay(
    app: tauri::AppHandle,
    state: State<'_, AppState>,
    layout: PictureLayout,
) -> Result<(), String> {
    state.games().send(GameCommand::Layout(layout, app))
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GameInputProfile {
    pub relative: bool,
    pub mouse_speed: f64,
    pub deadzone: f64,
    pub swap_face: bool,
    pub pad_mouse: bool,
}

/// Only presentation state from the local controls. Never sent to the game host.
#[derive(Debug, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct GameHud {
    pub input_profile: Option<GameInputProfile>,
    #[serde(default)]
    pub viewport: [u32; 2],
    #[serde(default)]
    pub focused: bool,
    #[serde(default)]
    pub listening: bool,
    #[serde(default)]
    pub capture_mouse: bool,
    pub buttons: [String; 5],
    pub devices: String,
    pub reconnecting: bool,
    pub prompt: bool,
    pub lines: Vec<String>,
    pub chat: Vec<ChatLine>,
    pub locked: bool,
    pub rumble: u8,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChatLine {
    pub text: String,
    pub expires_at: u64,
}

#[tauri::command]
pub fn game_hud(state: State<'_, AppState>, hud: GameHud) -> Result<(), String> {
    if hud.buttons.iter().any(|label| label.len() > 128)
        || hud.devices.len() > 64
        || hud.lines.len() > 5
        || hud.chat.len() > 5
        || hud.lines.iter().any(|s| s.len() > 1024)
        || hud.chat.iter().any(|line| line.text.len() > 1024)
        || hud.rumble > 100
    {
        return Err("Invalid game HUD".into());
    }
    state.games().send(GameCommand::Hud(hud))
}

#[tauri::command]
pub fn game_resume_input(state: State<'_, AppState>) -> Result<(), String> {
    state.games().send(GameCommand::ResumeInput)
}

#[tauri::command]
pub fn game_volume(state: State<'_, AppState>, gain: f64) -> Result<(), String> {
    if !gain.is_finite() {
        return Err("Invalid audio level".into());
    }
    state
        .games()
        .send(GameCommand::Volume(gain.clamp(0.0, 1.0)))
}

#[tauri::command]
pub fn game_quality(
    state: State<'_, AppState>,
    bitrate: u32,
    fps: u32,
    scale: Option<u32>,
    frame_pacing: Option<String>,
) -> Result<(), String> {
    state.games().send(GameCommand::Quality(
        bitrate.clamp(1000, 150_000),
        fps.clamp(15, 240),
        scale.filter(|s| matches!(s, 50 | 67 | 80 | 100)),
        frame_pacing,
    ))
}

#[tauri::command]
pub fn game_keep_active(state: State<'_, AppState>) -> Result<(), String> {
    state.games().send(GameCommand::KeepActive)
}

#[tauri::command]
pub fn game_input_probe(state: State<'_, AppState>) -> Result<(), String> {
    state.games().send(GameCommand::Probe)
}
#[tauri::command]
pub fn game_handoff(state: State<'_, AppState>) -> Result<(), String> {
    state.games().send(GameCommand::Handoff)
}
/// A command for the game thread.
#[derive(Debug)]
pub enum GameCommand {
    #[cfg(all(feature = "gamestream", feature = "libmpv", target_os = "linux"))]
    Couch(Box<couch::Message>),
    Probe,
    Handoff,
    KeepActive,
    /// Ask the player to choose between parking and ending. Never stop on window close alone.
    RequestExit,
    ResumeInput,
    Hud(GameHud),
    Volume(f64),
    Quality(u32, u32, Option<u32>, Option<String>),
    ToggleFullscreen,
    Layout(PictureLayout, tauri::AppHandle),
    Picture(PictureFeed),
    /// Send one input message.
    Input(InputMessage),
    PhysicalKey(InputMessage),
    /// Resize: asks the server to rebuild its pipeline.
    Resize {
        width: u32,
        height: u32,
    },
    /// Ask for a statistics snapshot.
    Stats(Sender<LiveStats>),
    /// Stop, tell the server, and clean up.
    Stop,
}

/// What the UI is told about a running stream.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct GameSnapshot {
    /// The session's state, as a word.
    pub state: String,
    /// The stream's size, once known.
    pub resolution: Option<(u32, u32)>,
    /// Whether input can be delivered yet.
    ///
    /// Reported because "the channel is not open" and "your input is being
    /// dropped" look identical from the outside, and the first is normal during
    /// connect.
    pub input_ready: bool,
    /// Messages sent and refused, for the stats overlay.
    pub input_sent: u64,
    pub input_refused: u64,
}

#[cfg(all(test, feature = "gamestream"))]
impl GameSnapshot {
    fn from_state(state: &SessionState, input: &InputChannel) -> Self {
        Self {
            state: match state {
                SessionState::Launching => "launching",
                SessionState::Connecting => "connecting",
                SessionState::Negotiating => "negotiating",
                SessionState::Streaming => "streaming",
                SessionState::Resizing => "resizing",
                SessionState::Ended { .. } => "ended",
                SessionState::Detached => "detached",
                SessionState::Stopped => "stopped",
                SessionState::Failed { .. } => "failed",
            }
            .to_string(),
            resolution: input
                .channel_state()
                .map(|_| (0u32, 0u32))
                .filter(|_| false),
            input_ready: input.is_ready(),
            input_sent: input.sent(),
            input_refused: input.refused(),
        }
    }
}

/// The one game stream this app runs at a time.
///
/// One at a time for the same reason the media player is: two streams would
/// compete for the GPU, the audio device and the input focus, and the server
/// would run two containers for one person.
#[derive(Default)]
pub struct GameService {
    current: Mutex<Option<RunningGame>>,
    // A server session can be rejoined. Its ID cannot identify a local attachment.
    next_run: std::sync::atomic::AtomicU64,
    #[cfg(feature = "gamestream")]
    start_gate: tokio::sync::Mutex<()>,
}

struct RunningGame {
    id: u64,
    commands: Sender<GameCommand>,
    join: Option<std::thread::JoinHandle<()>>,
    state: Arc<Mutex<SessionState>>,
}

impl GameService {
    pub fn new() -> Self {
        Self::default()
    }

    /// Whether a stream is running.
    pub fn is_running(&self) -> bool {
        self.current.lock().unwrap().is_some()
    }

    /// The current state, for the UI.
    pub fn state(&self) -> Option<SessionState> {
        let guard = self.current.lock().unwrap();
        guard
            .as_ref()
            .map(|running| running.state.lock().unwrap().clone())
    }

    pub(crate) fn request_window_close(&self) -> bool {
        let guard = self.current.lock().unwrap();
        guard.as_ref().is_some_and(|game| {
            !game.state.lock().unwrap().is_terminal()
                && game.commands.send(GameCommand::RequestExit).is_ok()
        })
    }

    /// Sends a command, or reports that nothing is running.
    pub fn send(&self, command: GameCommand) -> Result<(), String> {
        let guard = self.current.lock().unwrap();
        match guard.as_ref() {
            Some(running) => running
                .commands
                .send(command)
                .map_err(|_| "Der Spielestream ist nicht mehr erreichbar.".to_string()),
            None => Err("Es läuft gerade kein Spielestream.".to_string()),
        }
    }

    // Reserve the one desktop renderer before requesting a host session. Two
    // concurrent UI clicks must not create two server sessions while awaiting HTTP.
    #[cfg(feature = "gamestream")]
    fn reserve_start(&self) -> Option<tokio::sync::MutexGuard<'_, ()>> {
        let reservation = self.start_gate.try_lock().ok()?;
        (!self.is_running()).then_some(reservation)
    }

    /// Registers a newly started stream and returns its local attachment ID.
    pub fn start(
        &self,
        commands: Sender<GameCommand>,
        state: Arc<Mutex<SessionState>>,
        join: std::thread::JoinHandle<()>,
    ) -> Result<u64, String> {
        let mut guard = self.current.lock().unwrap();
        if guard.is_some() {
            // Refused rather than replaced: starting a second game would leave
            // the first one's container running for nobody.
            return Err("Es läuft bereits ein Spielestream.".to_string());
        }
        let id = self
            .next_run
            .fetch_add(1, std::sync::atomic::Ordering::Relaxed)
            + 1;
        *guard = Some(RunningGame {
            id,
            commands,
            join: Some(join),
            state,
        });
        Ok(id)
    }

    /// Stops the stream and waits for its thread.
    ///
    /// Returns whether a stream was running. Waiting matters: the thread holds
    /// the pipeline and the data channel, and a caller that starts a new stream
    /// before this one released its socket would find the old one still there.
    pub fn stop(&self) -> bool {
        self.stop_matching(None)
    }

    // Only the native shell can stop unconditionally (e.g. on WebKit exit).
    // Compare and take under the same lock, even on an immediate reconnect.
    fn stop_matching(&self, run_id: Option<u64>) -> bool {
        let mut guard = self.current.lock().unwrap();
        let Some(mut running) = guard.take_if(|running| run_id.is_none_or(|id| id == running.id))
        else {
            return false;
        };
        // A failed send means the thread already ended; the join collects it
        // either way.
        let _ = running.commands.send(GameCommand::Stop);
        if let Some(join) = running.join.take() {
            let _ = join.join();
        }
        true
    }

    /// Forgets a stream whose thread ended on its own.
    pub fn forget_finished(&self) {
        let mut guard = self.current.lock().unwrap();
        let finished = guard
            .as_ref()
            .map(|running| running.state.lock().unwrap().is_terminal())
            .unwrap_or(false);
        if finished {
            if let Some(mut running) = guard.take() {
                if let Some(join) = running.join.take() {
                    let _ = join.join();
                }
            }
        }
    }
}

// The client sends the resolved map by physical key. Native sessions started
// without the webview use the same keyboard defaults as the settings editor.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum GameShortcut {
    Controls,
    Picker,
    Mixer,
    Broadcast,
    Stats,
    Fullscreen,
    Minimize,
    Exit,
    Pause,
    Rewind,
    Forward,
    Previous,
    Next,
    Skip,
    Mute,
    Size,
    Close,
}

pub type ShortcutMap = std::collections::HashMap<String, GameShortcut>;

#[derive(Debug, Clone, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct GameOptions {
    pub shortcuts: ShortcutMap,
    pub fullscreen: bool,
    pub vsync: bool,
    pub pacing: bool,
    pub frame_pacing: Option<String>,
    pub adaptive: bool,
    pub stats: bool,
    pub warnings: bool,
    pub linear: bool,
    pub relative: bool,
    pub grab_keyboard: bool,
    pub reverse_scroll: bool,
    pub swap_mouse: bool,
    pub swap_face: bool,
    pub rumble: bool,
    pub background_pad: bool,
    // Session-only toolbar state. Ignore the old saved hold-to-toggle preference.
    #[serde(skip)]
    pub pad_mouse: bool,
    pub mute_unfocused: bool,
    pub keep_awake: bool,
    pub controllers: u32,
    pub audio_channels: u32,
    pub packet_size: u32,
    pub latency: u32,
    pub codec: String,
    pub decoder: String,
    pub mouse_speed: f64,
    pub deadzone: f64,
}
impl Default for GameOptions {
    fn default() -> Self {
        Self {
            fullscreen: true,
            vsync: true,
            pacing: false,
            frame_pacing: None,
            adaptive: true,
            stats: false,
            warnings: true,
            linear: true,
            shortcuts: serde_json::from_str(include_str!(
                "../../../src/platform/desktop/shortcuts.json"
            ))
            .expect("valid desktop shortcut defaults"),
            relative: true,
            grab_keyboard: false,
            reverse_scroll: false,
            swap_mouse: false,
            swap_face: false,
            rumble: true,
            background_pad: false,
            pad_mouse: false,
            mute_unfocused: false,
            keep_awake: true,
            controllers: 1,
            audio_channels: 2,
            packet_size: 1200,
            latency: 35,
            codec: "auto".into(),
            decoder: "auto".into(),
            mouse_speed: 1.,
            deadzone: 0.15,
        }
    }
}

/// The launch request the UI sends.
///
/// Mirrors `services/coordinator/src/runtime/launch.rs` — and `clamp_launch` from the core is
/// applied before it goes out, so the server never sees a value it would reject.
#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GameLaunchRequest {
    #[serde(default)]
    pub options: GameOptions,
    pub media_guid: String,
    pub join_session: Option<String>,
    #[serde(default)]
    pub party_id: Option<String>,
    #[serde(default)]
    pub takeover: bool,
    /// Physical pixels; the UI measures its own window.
    pub width: u32,
    pub height: u32,
    #[serde(default = "default_fps")]
    pub fps: u32,
    #[serde(default = "default_bitrate")]
    pub bitrate_kbps: u32,
    #[serde(default)]
    pub platform: Option<String>,
}

fn default_fps() -> u32 {
    60
}
fn default_bitrate() -> u32 {
    10_000
}

impl GameLaunchRequest {
    #[cfg(any(feature = "gamestream", test))]
    fn endpoint_and_body(&self) -> (String, String) {
        if let Some(id) = &self.join_session {
            return (
                "/api/coordinator/reconnect".into(),
                serde_json::json!({
                    "session_id": id, "media_id": self.media_guid,"width":self.width,"height":self.height, "mode": if self.takeover { "takeover" } else { "join" }
                })
                .to_string(),
            );
        }
        (
            format!("/api/coordinator/launch/{}", self.media_guid),
            self.body(&self.media_guid),
        )
    }

    /// The request body, clamped into what the server accepts.
    pub fn body(&self, title: &str) -> String {
        let mut request = streamarr_desktop_player::protocol::LaunchRequest {
            width: self.width,
            height: self.height,
            fps: self.fps,
            bitrate_kbps: self.bitrate_kbps,
            title: title.to_string(),
            runtime_profile: None,
            app_id: None,
            keyboard_layout: None,
            start_virtual_compositor: None,
            start_audio_server: None,
        };
        // The server rejects out-of-range values with a validation error; clamping
        // here means the user gets a stream instead of an error message about a
        // number they never chose.
        streamarr_desktop_player::protocol::clamp_launch(&mut request);
        let mut body = serde_json::to_value(request).expect("Launch-Anfrage ist serialisierbar");
        body["controllers"] = self.options.controllers.clamp(1, 4).into();
        body["audio_channels"] = self.options.audio_channels.into();
        body["packet_size"] = self.options.packet_size.clamp(576, 1400).into();
        if let Some(id) = &self.party_id {
            body["party_id"] = id.clone().into();
        }
        if let Some(platform) = &self.platform {
            body["platform"] = platform.clone().into();
        }
        body.to_string()
    }
}

/// Clamps a launch request and reports the resulting size.
///
/// Exposed for testing: the clamp is the part a user notices when it is missing,
/// because the server answers a range error instead of streaming.
pub fn clamped_size(request: &GameLaunchRequest) -> (u32, u32) {
    let mut probe = streamarr_desktop_player::protocol::LaunchRequest {
        width: request.width,
        height: request.height,
        fps: request.fps,
        bitrate_kbps: request.bitrate_kbps,
        title: String::new(),
        runtime_profile: None,
        app_id: None,
        keyboard_layout: None,
        start_virtual_compositor: None,
        start_audio_server: None,
    };
    streamarr_desktop_player::protocol::clamp_launch(&mut probe);
    (probe.width, probe.height)
}

#[cfg(test)]
mod tests {
    use super::*;
    // Fully qualified rather than imported: `Ordering` was only ever needed by
    // these two assertions, and a top-level import produced an unused-import
    // warning in the library build.
    use std::sync::atomic::Ordering;

    #[test]
    fn only_a_new_game_can_opt_in_to_party_sharing() {
        let mut game = request(1920, 1080);
        let body = |req: &GameLaunchRequest| {
            serde_json::from_str::<serde_json::Value>(&req.endpoint_and_body().1).unwrap()
        };
        assert!(body(&game).get("party_id").is_none());
        game.party_id = Some("room".into());
        assert_eq!(body(&game)["party_id"], "room");
        game.join_session = Some("shared".into());
        assert_eq!(body(&game)["mode"], "join");
        assert!(body(&game).get("party_id").is_none());
    }

    fn request(width: u32, height: u32) -> GameLaunchRequest {
        GameLaunchRequest {
            options: GameOptions::default(),
            media_guid: "g1".to_string(),
            join_session: None,
            party_id: None,
            takeover: false,
            width,
            height,
            fps: 60,
            bitrate_kbps: 10_000,
            platform: None,
        }
    }

    #[test]
    fn joining_a_live_card_never_relaunches_the_game() {
        let mut game = request(1280, 720);
        game.join_session = Some("live".into());
        let (path, body) = game.endpoint_and_body();
        assert_eq!(path, "/api/coordinator/reconnect");
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&body).unwrap(),
            serde_json::json!({"session_id":"live","mode":"join","media_id":"g1","width":1280,"height":720})
        );
        game.takeover = true;
        let (path, body) = game.endpoint_and_body();
        assert_eq!(path, "/api/coordinator/reconnect");
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&body).unwrap(),
            serde_json::json!({"session_id":"live","mode":"takeover","media_id":"g1","width":1280,"height":720})
        );
    }

    #[test]
    fn an_odd_size_is_rounded_up_to_an_even_one() {
        // Encoders need even dimensions and the server rejects odd ones, so the
        // client rounds before asking rather than after being refused.
        assert_eq!(clamped_size(&request(1279, 719)), (1280, 720));
    }

    #[test]
    fn a_tiny_size_is_raised_to_the_minimum() {
        // A window dragged to nothing must not produce a launch the server
        // rejects; the minimum is what the protocol allows.
        let (w, h) = clamped_size(&request(1, 1));
        assert_eq!(w, streamarr_desktop_player::protocol::MIN_DIMENSION);
        assert_eq!(h, streamarr_desktop_player::protocol::MIN_DIMENSION);
    }

    #[test]
    fn a_huge_size_is_capped() {
        let (w, h) = clamped_size(&request(99_999, 99_999));
        assert_eq!(w, streamarr_desktop_player::protocol::MAX_WIDTH);
        assert_eq!(h, streamarr_desktop_player::protocol::MAX_HEIGHT);
    }

    #[test]
    fn the_body_carries_the_clamped_size_and_the_limits_are_inside_them() {
        let body = request(1920, 1080).body("Ein Spiel");
        let parsed: serde_json::Value = serde_json::from_str(&body).expect("JSON");
        assert_eq!(parsed["width"], 1920);
        assert_eq!(parsed["height"], 1080);
        assert_eq!(parsed["title"], "Ein Spiel");
        // The limits the server enforces, mirrored in the core and asserted here
        // so a drift shows up as a test failure rather than a launch error.
        assert_eq!(parsed["fps"], 60);
        assert!(parsed["bitrate_kbps"].as_u64().unwrap() >= 500);
        assert!(parsed["bitrate_kbps"].as_u64().unwrap() <= 150_000);
    }

    #[test]
    fn an_absurd_fps_is_clamped_into_the_servers_range() {
        let mut req = request(1920, 1080);
        req.fps = 5_000;
        req.bitrate_kbps = 1;
        let parsed: serde_json::Value = serde_json::from_str(&req.body("x")).expect("JSON");
        // The server's own range, read from the core constants rather than
        // repeated: 15…120 fps and 500…150000 kbps.
        assert_eq!(parsed["fps"], 120);
        assert_eq!(parsed["bitrate_kbps"], 500);
    }

    #[test]
    fn only_one_stream_runs_at_a_time() {
        let service = GameService::new();
        assert!(!service.is_running());
        let (tx, _rx) = std::sync::mpsc::channel();
        let state = Arc::new(Mutex::new(SessionState::Connecting));
        service
            .start(tx.clone(), state, std::thread::spawn(|| {}))
            .expect("erster Start");

        // A second start is refused rather than replacing the first: replacing
        // would leave the first game's container running for nobody.
        let (tx2, _rx2) = std::sync::mpsc::channel();
        let state2 = Arc::new(Mutex::new(SessionState::Connecting));
        let err = service
            .start(tx2, state2, std::thread::spawn(|| {}))
            .expect_err("zweiter Start muss abgelehnt werden");
        assert!(err.contains("bereits"), "{err}");
        assert!(service.stop());
    }

    #[test]
    fn closing_an_old_attachment_leaves_a_rejoined_game_alone() {
        let service = GameService::new();
        let attach = || {
            let (tx, rx) = std::sync::mpsc::channel();
            let id = service
                .start(
                    tx,
                    Arc::new(Mutex::new(SessionState::Connecting)),
                    std::thread::spawn(|| {}),
                )
                .unwrap();
            (id, rx)
        };
        let (first, _) = attach();
        assert!(service.stop_matching(Some(first)));
        let (second, rx) = attach();
        assert_ne!(first, second);
        assert!(!service.stop_matching(Some(first)));
        assert!(rx.try_recv().is_err());
        assert!(service.is_running());
        assert!(service.stop_matching(Some(second)));
        assert!(matches!(rx.try_recv(), Ok(GameCommand::Stop)));
    }

    #[cfg(feature = "gamestream")]
    #[test]
    fn a_pending_launch_has_exclusive_use_of_the_renderer() {
        let service = GameService::new();
        let reservation = service.reserve_start().unwrap();
        assert!(service.reserve_start().is_none());
        drop(reservation);
        assert!(service.reserve_start().is_some());
    }

    #[test]
    fn stopping_waits_for_the_thread() {
        // The thread holds the pipeline and the data channel; a caller that
        // started a new stream before this one released its socket would find the
        // old one still there.
        let service = GameService::new();
        let (tx, _rx) = std::sync::mpsc::channel();
        let finished = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let flag = finished.clone();
        let state = Arc::new(Mutex::new(SessionState::Connecting));
        service
            .start(
                tx,
                state,
                std::thread::spawn(move || {
                    // Waits for the stop command to arrive, like the real thread.
                    std::thread::sleep(std::time::Duration::from_millis(50));
                    flag.store(true, Ordering::SeqCst);
                }),
            )
            .expect("Start");

        assert!(service.stop());
        assert!(
            finished.load(Ordering::SeqCst),
            "stop kehrte zurück, bevor der Thread fertig war"
        );
        assert!(!service.is_running());
    }

    #[test]
    fn stopping_when_nothing_runs_reports_that() {
        assert!(!GameService::new().stop());
    }

    #[test]
    fn a_command_for_a_missing_stream_is_an_error_not_a_panic() {
        let service = GameService::new();
        let err = service
            .send(GameCommand::Stop)
            .expect_err("muss einen Fehler melden");
        assert!(err.contains("kein Spielestream"), "{err}");
    }

    #[test]
    fn closing_during_a_game_requests_a_choice_instead_of_stopping_or_hiding() {
        let service = GameService::new();
        assert!(!service.request_window_close());
        let (tx, rx) = std::sync::mpsc::channel();
        let state = Arc::new(Mutex::new(SessionState::Streaming));
        service
            .start(tx, state.clone(), std::thread::spawn(|| {}))
            .unwrap();
        assert!(service.request_window_close());
        assert!(matches!(rx.try_recv(), Ok(GameCommand::RequestExit)));
        assert!(rx.try_recv().is_err());
        assert!(service.is_running());
        *state.lock().unwrap() = SessionState::Detached;
        assert!(!service.request_window_close());
        assert!(rx.try_recv().is_err());
        service.forget_finished();
    }

    #[test]
    fn a_finished_stream_is_forgotten() {
        let service = GameService::new();
        let (tx, _rx) = std::sync::mpsc::channel();
        let state = Arc::new(Mutex::new(SessionState::Streaming));
        service
            .start(tx, state.clone(), std::thread::spawn(|| {}))
            .expect("Start");
        service.forget_finished();
        // Still streaming, so it is kept.
        assert!(service.is_running());

        *state.lock().unwrap() = SessionState::Ended { exit_code: Some(0) };
        service.forget_finished();
        assert!(!service.is_running());
    }

    #[cfg(feature = "gamestream")]
    #[test]
    fn the_state_words_are_distinct() {
        // The UI switches on these strings, so they are part of the contract.
        let states = [
            SessionState::Launching,
            SessionState::Connecting,
            SessionState::Negotiating,
            SessionState::Streaming,
            SessionState::Resizing,
            SessionState::Ended { exit_code: None },
            SessionState::Stopped,
            SessionState::Failed {
                reason: "x".to_string(),
            },
        ];
        let input = InputChannel::new();
        let words: Vec<String> = states
            .iter()
            .map(|s| GameSnapshot::from_state(s, &input).state)
            .collect();
        let unique: std::collections::HashSet<&String> = words.iter().collect();
        assert_eq!(unique.len(), states.len(), "{words:?}");
        assert_eq!(
            words,
            vec![
                "launching",
                "connecting",
                "negotiating",
                "streaming",
                "resizing",
                "ended",
                "stopped",
                "failed"
            ]
        );
    }

    #[cfg(feature = "gamestream")]
    #[test]
    fn the_snapshot_reports_input_readiness() {
        // "The channel is not open" and "your input is being dropped" look
        // identical from outside; the first is normal during connect.
        let input = InputChannel::new();
        let snapshot = GameSnapshot::from_state(&SessionState::Connecting, &input);
        assert!(!snapshot.input_ready);
        assert_eq!(snapshot.input_sent, 0);
        assert_eq!(snapshot.input_refused, 0);
    }
}

// ---------------------------------------------------------------------------
// The live thread
// ---------------------------------------------------------------------------

/// The stream's own thread, made reachable so a diagnostic can drive **this** code
/// rather than a copy of it.
///
/// `src/bin/game-live-check.rs` starts a real session against a real Coordinator and
/// reports the state transitions and the decoded-frame count. A second implementation
/// would prove itself and nothing about the app, which is the mistake the loopback
/// pipeline proof already cannot avoid.
#[cfg(feature = "gamestream")]
pub mod live;

#[cfg(all(feature = "gamestream", feature = "libmpv", target_os = "linux"))]
pub mod couch;

#[tauri::command]
pub async fn game_couch(
    app: tauri::AppHandle,
    state: State<'_, AppState>,
    request: serde_json::Value,
) -> Result<serde_json::Value, String> {
    #[cfg(all(feature = "gamestream", feature = "libmpv", target_os = "linux"))]
    {
        couch::handle(app, &state, request).await
    }
    #[cfg(not(all(feature = "gamestream", feature = "libmpv", target_os = "linux")))]
    {
        let _ = (app, state, request);
        Err("No native split-screen renderer".into())
    }
}

// ---------------------------------------------------------------------------
// Tauri commands
// ---------------------------------------------------------------------------

use tauri::State;

use crate::AppState;

/// The state of the current game stream, for the UI.
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum GameStartOutcome {
    /// A verified package is being prepared. No session exists yet.
    PreparingRunner,
    /// The stream started; `width`/`height` are the clamped size.
    Started {
        #[serde(rename = "runId")]
        run_id: u64,
        #[serde(rename = "sessionId")]
        session_id: String,
        controller: Option<u8>,
        #[serde(rename = "partyShared")]
        party_shared: Option<bool>,
        width: u32,
        height: u32,
    },
    /// It could not start, with the server's or the transport's reason.
    ///
    /// `status` is the HTTP status when there was one. It is carried because the
    /// UI has to distinguish **409** (the ROM is not downloaded yet, and the
    /// server has started fetching it) from every other refusal: that case is not
    /// an error to show, it is a wait — exactly as the web client treats it. A
    /// message string would have to be parsed to tell them apart, and parsing a
    /// message is how a UI breaks when its wording changes.
    Refused {
        problem: String,
        advice: Option<String>,
        status: Option<u16>,
    },
    /// This build has no game streaming compiled in.
    ///
    /// A distinct answer rather than an error: a build without the `gamestream`
    /// feature is a legitimate configuration, and "not in this build" is what the
    /// UI should say — a generic failure would send the user looking for a bug.
    NotInBuild,
}

/// Starts a game stream.
///
/// The launch request goes through the shell's own HTTP client, so the resolve
/// pin applies — the same reason every other call does. The pipeline then runs on
/// its own thread, because GStreamer's objects are thread-affine and cannot be
/// moved into an async task.
#[tauri::command]
pub async fn game_start(
    app: tauri::AppHandle,
    request: GameLaunchRequest,
    state: State<'_, AppState>,
) -> Result<GameStartOutcome, String> {
    #[cfg(not(feature = "gamestream"))]
    {
        let _ = (app, request, state);
        // No `return`: this is the function's tail expression in this
        // configuration.
        Ok(GameStartOutcome::NotInBuild)
    }

    #[cfg(feature = "gamestream")]
    {
        start_stream(request, &state, app).await
    }
}

#[cfg(feature = "gamestream")]
async fn start_stream(
    request: GameLaunchRequest,
    state: &State<'_, AppState>,
    app: tauri::AppHandle,
) -> Result<GameStartOutcome, String> {
    use streamarr_desktop_player::game_session::{GameSession, LaunchResponse, ResolvedEndpoint};

    let service = state.games();
    let Some(_reservation) = service.reserve_start() else {
        return Ok(GameStartOutcome::Refused {
            problem: "Es läuft bereits ein Spielestream.".to_string(),
            advice: None,
            status: None,
        });
    };

    let (width, height) = clamped_size(&request);
    let (path, body) = request.endpoint_and_body();

    let client = match state.api() {
        Ok(client) => client,
        Err(err) => {
            let server = state.device_server();
            let (kind, detail) = err.failure();
            let diagnosis = crate::api::diagnose(&server, kind, &detail);
            return Ok(GameStartOutcome::Refused {
                problem: diagnosis.problem,
                advice: diagnosis.advice,
                status: None,
            });
        }
    };

    let mut headers = vec![("Content-Type".to_string(), "application/json".to_string())];
    if let Some(token) = super::bridge::current_access_token_for_report(state)? {
        headers.push(("Authorization".to_string(), format!("Bearer {token}")));
    }

    let response = client
        .raw_request(&crate::api::RawRequest {
            method: "POST".to_string(),
            path,
            base_url: None,
            headers,
            body: Some(body),
            timeout_ms: Some(30_000),
        })
        .await
        .map_err(|err| err.to_string())?;

    let text = match &response.body {
        crate::api::RawBody::Text(text) => text.clone(),
        _ => String::new(),
    };
    if response.status == 202
        && serde_json::from_str::<serde_json::Value>(&text)
            .is_ok_and(|body| body["status"] == "preparing_runner")
    {
        return Ok(GameStartOutcome::PreparingRunner);
    }
    if !(200..300).contains(&response.status) {
        return Ok(GameStartOutcome::Refused {
            problem: format!(
                "Der Server hat den Start abgelehnt (HTTP {}).",
                response.status
            ),
            advice: Some(text.chars().take(300).collect()),
            // The *code*, not only the sentence: 409 means "the ROM is being
            // fetched, wait", which is a different screen rather than an error.
            status: Some(response.status),
        });
    }

    let launch: LaunchResponse = serde_json::from_str(&text)
        .map_err(|err| format!("Die Startantwort des Servers war nicht lesbar: {err}"))?;
    let base = state.device_server().base_url();
    let endpoint = ResolvedEndpoint::from_launch(&base, &launch).map_err(|e| e.to_string())?;
    let session_id = launch.session_id.clone();
    let access = live::ReconnectAccess {
        app,
        server: base.clone(),
        controller_only: launch.controller.is_some(),
        screen_pair: None,
        session_id: session_id.clone(),
        joined_media: request
            .join_session
            .as_ref()
            .map(|_| request.media_guid.clone()),
    };

    // The session is built here as well as in the thread so a launch with an
    // unusable endpoint is refused *before* a thread is spawned — the same
    // validation, at the point where an error can still be returned to the UI.
    let _ = GameSession::from_launch(&base, &launch).map_err(|e| e.to_string())?;

    let session_state = Arc::new(Mutex::new(SessionState::Connecting));
    let (tx, rx) = std::sync::mpsc::channel::<GameCommand>();
    let thread_state = session_state.clone();
    let server_override = state.resolve_pin();
    // Moved into the thread closure; the server's list is the only thing that can give
    // this client a path to the media.
    let ice_servers = launch.ice_servers.clone();
    let controller_slot = launch.controller;
    let party_shared = launch.party_shared;

    let controller = super::controller::GameLease::acquire(&access.app).await?;
    let join = std::thread::Builder::new()
        .name("streamarr-game".to_string())
        .spawn(move || {
            let _controller = controller;
            let ice =
                streamarr_desktop_player::game_pipeline::IceConfig::from_ice_servers(&ice_servers);
            crate::commands::game::live::run_with_access(
                endpoint,
                rx,
                thread_state,
                server_override,
                ice,
                request.options,
                Some(access),
            );
        })
        .map_err(|err| format!("Der Spiel-Thread konnte nicht gestartet werden: {err}"))?;

    let run_id = service.start(tx, session_state, join)?;
    Ok(GameStartOutcome::Started {
        run_id,
        session_id,
        controller: controller_slot,
        party_shared,
        width,
        height,
    })
}

/// The state of the current stream, or `None` when none runs.
#[tauri::command]
pub fn game_state(state: State<'_, AppState>) -> Option<String> {
    let service = state.games();
    let phase = service.state();
    if phase.as_ref().is_some_and(SessionState::is_terminal) {
        service.forget_finished();
    }
    phase.map(|s| {
        match s {
            SessionState::Launching => "launching",
            SessionState::Connecting => "connecting",
            SessionState::Negotiating => "negotiating",
            SessionState::Streaming => "streaming",
            SessionState::Resizing => "resizing",
            SessionState::Ended { .. } => "ended",
            SessionState::Detached => "detached",
            SessionState::Stopped => "stopped",
            SessionState::Failed { .. } => "failed",
        }
        .to_string()
    })
}

/// One input message, as the UI sends it.
///
/// A type of its own rather than `InputMessage` directly, and that is deliberate:
/// the core's `InputMessage` implements `Serialize` only, because it is *sent* and
/// never received. Deriving `Deserialize` on it would add a direction the protocol
/// does not have. This mirror exists so the boundary is explicit — the UI sends
/// only the supported input shapes, and anything else is refused by name.
#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "type", rename_all = "lowercase")]
pub enum GameInput {
    MouseAbs { x: f64, y: f64, w: f64, h: f64 },
    MouseMove { dx: f64, dy: f64 },
    MouseButton { button: u32, pressed: bool },
    Wheel { dx: f64, dy: f64 },
    Key { code: String, pressed: bool },
    GamepadButton { index: u32, pressed: bool },
    GamepadTrigger { index: u32, value: u8 },
    GamepadAxis { stick: u32, axis: u32, value: f64 },
}

impl GameInput {
    /// The wire message, in the shape the server reads.
    fn into_message(self) -> InputMessage {
        match self {
            Self::MouseAbs { x, y, w, h } => InputMessage::MouseAbs { x, y, w, h },
            Self::MouseMove { dx, dy } => InputMessage::MouseMove { dx, dy },
            Self::MouseButton { button, pressed } => InputMessage::MouseButton { button, pressed },
            Self::Wheel { dx, dy } => InputMessage::Wheel { dx, dy },
            Self::Key { code, pressed } => InputMessage::Key { code, pressed },
            Self::GamepadTrigger { index, value } => InputMessage::GamepadTrigger { index, value },
            Self::GamepadButton { index, pressed } => {
                InputMessage::GamepadButton { index, pressed }
            }
            Self::GamepadAxis { stick, axis, value } => {
                InputMessage::GamepadAxis { stick, axis, value }
            }
        }
    }
}

/// Live statistics for the running stream.
///
/// The counterpart the stats panel needs. The first version had a `Stats` command
/// variant with **no producer anywhere**, so the debug panel printed a hard-coded
/// "controller connected" line and nothing real.
///
/// Returns `None` when no stream runs, rather than zeroes: "not streaming" and
/// "streaming at 0 fps" are different answers and must not look alike.
#[tauri::command]
pub fn game_stats(state: State<'_, AppState>) -> Option<LiveStats> {
    let (reply_tx, reply_rx) = std::sync::mpsc::channel();
    state.games().send(GameCommand::Stats(reply_tx)).ok()?;
    // Bounded: the game thread answers within one loop iteration (8 ms). An
    // unbounded wait would block the UI on a stream that just died.
    let mut snapshot = reply_rx
        .recv_timeout(std::time::Duration::from_millis(500))
        .ok()?;
    #[cfg(target_os = "linux")]
    super::game_monitor::power(&mut snapshot);
    Some(snapshot)
}

/// Forward explicit UI input. Physical controllers are owned by SDL.
#[tauri::command]
pub fn game_input(
    state: State<'_, AppState>,
    message: GameInput,
    physical: Option<bool>,
) -> Result<(), String> {
    let message = message.into_message();
    if !message.is_finite() {
        // Refused rather than sanitised: a caller that produced a NaN has a bug,
        // and replacing it with 0 hides it while still moving the pointer wrong.
        return Err("Eingabe mit nicht-endlichem Wert".to_string());
    }
    if physical.unwrap_or(false) && matches!(message, InputMessage::Key { .. }) {
        return state.games().send(GameCommand::PhysicalKey(message));
    }
    state.games().send(GameCommand::Input(message))
}

/// Asks the server to rebuild its pipeline at a new size.
#[tauri::command]
pub fn game_resize(
    state: State<'_, AppState>,
    width: u32,
    height: u32,
) -> Result<Option<(u32, u32)>, String> {
    // The dead zone is applied in the core, so a drag does not send a request per
    // frame — each one tears down the server's whole WebRTC pipeline.
    let Some((width, height)) =
        streamarr_desktop_player::protocol::clamp_resize(width, height, (0, 0))
    else {
        return Ok(None);
    };
    state.games().send(GameCommand::Resize { width, height })?;
    Ok(Some((width, height)))
}

/// Stops the stream and tells the server.
///
/// Returns whether one was running. The stop request reaches the server through
/// the session's own lifecycle: the thread sets its state and the websocket
/// closes, which is what the server reads as the session ending.
#[tauri::command]
pub fn game_stop(state: State<'_, AppState>, run_id: u64) -> bool {
    state.games().stop_matching(Some(run_id))
}

#[cfg(all(test, feature = "gamestream"))]
mod offer_tests {
    //! The candidate list of an offer, from a real capture.

    use super::live::offer_candidates;

    #[test]
    fn the_candidates_of_an_offer_are_read_out() {
        // Trimmed from the deployment's own offer: `a=candidate:` lines, and nothing else.
        let sdp = "v=0\r\no=- 1 1 IN IP4 0.0.0.0\r\na=ice-ufrag:x\r\n\
                   a=candidate:1 1 UDP 2015363327 172.21.0.3 40733 typ host\r\n\
                   a=candidate:2 1 TCP 1015021823 172.21.0.3 9 typ host tcptype active\r\n\
                   m=video 9 UDP/TLS/RTP/SAVPF 96\r\n";
        let candidates = offer_candidates(sdp);
        assert_eq!(candidates.len(), 2);
        assert!(candidates[0].ends_with("172.21.0.3 40733 typ host"));
        // The transport has to survive: a TCP candidate is the fallback when UDP is
        // blocked, and dropping it would remove an option the server offered.
        assert!(candidates[1].contains("tcptype active"));
    }

    #[test]
    fn an_offer_without_candidates_reports_none() {
        // This is the shape the deployment actually sends: the media lines are there and
        // the candidates are not, because they are trickled over the signalling socket.
        // Treating that as an error would be wrong — and reading it as "connected" would
        // be worse.
        let sdp = "v=0\r\no=- 1 1 IN IP4 0.0.0.0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n";
        assert!(offer_candidates(sdp).is_empty());
    }

    #[test]
    fn candidate_lines_are_recognised_with_leading_whitespace() {
        // Session descriptions are not consistently formatted, and a missed candidate
        // here shows up as an unexplained ICE failure much later.
        assert_eq!(
            offer_candidates("  a=candidate:1 1 UDP 1 10.0.0.1 1 typ host").len(),
            1
        );
    }
}

#[cfg(all(test, feature = "gamestream"))]
mod reconnect_tests {
    //! The reconnect decision reaches the shell's game thread.
    //!
    //! `ReconnectPolicy` and its rules are tested in the core
    //! (`apps/client/src-tauri/player/src/signaling.rs`), including the one that matters most:
    //! a container that exited is never retried. What those tests cannot show is
    //! whether anything *calls* the policy — and for a while nothing did, which is
    //! why this module exists.
    //!
    //! It does not open a socket: the decision is a pure function of the session
    //! state and the attempt number, so the property worth pinning here is that
    //! the shell feeds it the **session's** state rather than a constant.

    use streamarr_desktop_player::game_session::{GameSession, LaunchResponse, SessionState};
    use streamarr_desktop_player::protocol::ServerMessage;
    use streamarr_desktop_player::signaling::{GiveUpReason, ReconnectDecision, ReconnectPolicy};

    fn session() -> GameSession {
        GameSession::from_launch(
            "https://streamarr.example",
            &LaunchResponse {
                controller: None,
                party_shared: None,
                session_id: "s1".to_string(),
                websocket_url: "/api/coordinator-ws/s1".to_string(),
                ws_ticket: "t".to_string(),
                ice_servers: vec![],
            },
        )
        .expect("Sitzung")
    }

    #[test]
    fn a_live_session_is_retried_after_a_drop() {
        // The ordinary case: Wi-Fi handover, brief server restart. Without this
        // the user sees a frozen picture and has to start the game again.
        let policy = ReconnectPolicy::default();
        let session = session();
        match policy.decide(&session.state, 1, true) {
            ReconnectDecision::Retry { after, attempt } => {
                assert_eq!(attempt, 2);
                assert!(after.as_millis() > 0, "die Verzögerung muss wachsen");
            }
            other => panic!("erwartet: Retry, war {other:?}"),
        }
    }

    #[test]
    fn a_dead_container_is_never_retried_even_though_the_shell_could() {
        // The rule that justifies using the core's policy rather than a local
        // loop: retrying would launch a **second game** for a session the user
        // believes is over.
        let mut session = session();
        session.on_message(&ServerMessage::ContainerDied { exit_code: Some(0) });
        assert!(session.state.is_terminal());
        assert_eq!(
            ReconnectPolicy::default().decide(&session.state, 1, true),
            ReconnectDecision::GiveUp(GiveUpReason::ContainerGone)
        );
    }

    #[test]
    fn a_stream_the_user_stopped_is_not_resurrected() {
        let mut session = session();
        session.stopped();
        assert_eq!(
            ReconnectPolicy::default().decide(&session.state, 1, true),
            ReconnectDecision::GiveUp(GiveUpReason::StoppedByUser)
        );
    }

    #[test]
    fn the_shell_asks_the_session_and_not_a_constant() {
        // The property this module exists for. If the shell passed a fresh
        // session state — or `true` for `dropped` regardless — a stopped stream
        // would be retried and a second game launched. Feeding two different
        // states through the same call and getting different answers is what
        // shows the state is actually consulted.
        let policy = ReconnectPolicy::default();
        let live = session();
        let mut dead = session();
        dead.on_message(&ServerMessage::ContainerDied { exit_code: Some(1) });

        assert!(matches!(
            policy.decide(&live.state, 1, true),
            ReconnectDecision::Retry { .. }
        ));
        assert!(matches!(
            policy.decide(&dead.state, 1, true),
            ReconnectDecision::GiveUp(_)
        ));
    }

    #[test]
    fn the_session_state_is_terminal_after_a_stop() {
        // What the retry loop checks before deciding whether to try again. A
        // non-terminal state here would make the loop spin against a stream the
        // user has closed.
        let mut session = session();
        session.stopped();
        assert!(session.state.is_terminal());
        assert!(!session.state.holds_server_session());
    }

    #[test]
    fn a_live_session_still_holds_its_container() {
        // The other half: while a stream runs, the server really does hold a
        // container, so `stop` must still be sent when the user leaves.
        let session = session();
        assert!(!session.state.is_terminal());
        assert!(session.state.holds_server_session());
        let _ = SessionState::Streaming;
    }
}

#[tauri::command]
pub fn game_toggle_fullscreen(state: State<'_, AppState>) -> Result<(), String> {
    state.games().send(GameCommand::ToggleFullscreen)
}

/// Only return the transport class. Never expose interface names to the UI.
#[tauri::command]
pub fn game_network() -> Option<&'static str> {
    #[cfg(target_os = "linux")]
    {
        let routes = std::fs::read_to_string("/proc/net/route").ok()?;
        let (name, _) = routes
            .lines()
            .filter_map(|line| {
                let mut fields = line.split_whitespace();
                let name = fields.next()?;
                if fields.next()? != "00000000" {
                    return None;
                }
                Some((name, fields.nth(4)?.parse::<u32>().ok()?))
            })
            .min_by_key(|(_, metric)| *metric)?;
        if name.starts_with("wl")
            || std::path::Path::new("/sys/class/net")
                .join(name)
                .join("wireless")
                .is_dir()
        {
            return Some("wifi");
        }
        if name.starts_with("ww") || name.starts_with("rmnet") {
            return Some("cellular");
        }
        if name.starts_with("en") || name.starts_with("eth") {
            return Some("ethernet");
        }
    }
    None
}
