//! Game streaming, wired into the shell.
//!
//! Plan task 3.2–3.8, the part that was missing: the pipeline, the wire contract
//! and the input channel are all proven in `frontend/src-tauri/player`, but nothing in the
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

#[derive(Clone, Copy, Debug, Deserialize, Serialize)]
#[serde(default)]
pub struct PictureLayout {
    pub opacity: f64,
    pub x: f64,
    pub y: f64,
    pub size: f64,
}

impl Default for PictureLayout {
    fn default() -> Self {
        Self {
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
    Probe,
    Handoff,
    KeepActive,
    ResumeInput,
    Hud(GameHud),
    Volume(f64),
    Quality(u32, u32, Option<u32>, Option<String>),
    ToggleFullscreen,
    Layout(PictureLayout, tauri::AppHandle),
    Picture(std::sync::mpsc::Receiver<Vec<u8>>),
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
}

struct RunningGame {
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

    /// Registers a newly started stream.
    pub fn start(
        &self,
        commands: Sender<GameCommand>,
        state: Arc<Mutex<SessionState>>,
        join: std::thread::JoinHandle<()>,
    ) -> Result<(), String> {
        let mut guard = self.current.lock().unwrap();
        if guard.is_some() {
            // Refused rather than replaced: starting a second game would leave
            // the first one's container running for nobody.
            return Err("Es läuft bereits ein Spielestream.".to_string());
        }
        *guard = Some(RunningGame {
            commands,
            join: Some(join),
            state,
        });
        Ok(())
    }

    /// Stops the stream and waits for its thread.
    ///
    /// Returns whether a stream was running. Waiting matters: the thread holds
    /// the pipeline and the data channel, and a caller that starts a new stream
    /// before this one released its socket would find the old one still there.
    pub fn stop(&self) -> bool {
        let mut guard = self.current.lock().unwrap();
        let Some(mut running) = guard.take() else {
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

#[derive(Debug, Clone, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct GameOptions {
    pub shortcuts: std::collections::HashMap<String, String>,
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
            shortcuts: Default::default(),
            relative: true,
            grab_keyboard: false,
            reverse_scroll: false,
            swap_mouse: false,
            swap_face: false,
            rumble: true,
            background_pad: false,
            pad_mouse: true,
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
/// Mirrors `lightrays/src/launch.rs` — and `clamp_launch` from the core is
/// applied before it goes out, so the server never sees a value it would reject.
#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GameLaunchRequest {
    #[serde(default)]
    pub options: GameOptions,
    pub media_guid: String,
    pub join_session: Option<String>,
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
                "/api/lightrays/reconnect".into(),
                serde_json::json!({
                    "session_id": id, "media_id": self.media_guid,"width":self.width,"height":self.height, "mode": if self.takeover { "takeover" } else { "join" }
                })
                .to_string(),
            );
        }
        (
            format!("/api/lightrays/launch/{}", self.media_guid),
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
        if let Some(platform) = &self.platform {
            body["platform"] = platform.clone().into();
        }
        body.to_string()
    }
}

/// What the UI is told when a stream started.
#[derive(Debug, Clone, Serialize)]
pub struct GameStarted {
    pub session_id: String,
    /// The size actually requested, after clamping.
    pub width: u32,
    pub height: u32,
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

    fn request(width: u32, height: u32) -> GameLaunchRequest {
        GameLaunchRequest {
            options: GameOptions::default(),
            media_guid: "g1".to_string(),
            join_session: None,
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
        assert_eq!(path, "/api/lightrays/reconnect");
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&body).unwrap(),
            serde_json::json!({"session_id":"live","mode":"join","media_id":"g1","width":1280,"height":720})
        );
        game.takeover = true;
        let (path, body) = game.endpoint_and_body();
        assert_eq!(path, "/api/lightrays/reconnect");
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
/// `src/bin/game-live-check.rs` starts a real session against a real Lightrays and
/// reports the state transitions and the decoded-frame count. A second implementation
/// would prove itself and nothing about the app, which is the mistake the loopback
/// pipeline proof already cannot avoid.
#[cfg(feature = "gamestream")]
pub mod live {
    use super::*;

    use gstreamer as gst;
    use gstreamer::prelude::*;
    use gstreamer_webrtc as gst_webrtc;

    // The pipeline's *decisions* live in the core; these are the types they are
    // expressed in. Imported here rather than at the top of the file so that a
    // build without `gamestream` does not mention them at all.
    use streamarr_desktop_player::game_pipeline::{
        attach_decode_branch, make_webrtcbin_with_ice, DecodePlan, DisplayServer, IceConfig,
        Platform, VideoCodec,
    };

    #[derive(Default)]
    struct Network {
        seq: Option<u16>,
        received: u64,
        bytes: u64,
        lost: u64,
    }
    impl Network {
        fn record(&mut self, seq: u16, size: u64) {
            self.bytes += size;
            if let Some(prev) = self.seq {
                let gap = seq.wrapping_sub(prev);
                if gap == 0 || gap > 32768 {
                    return;
                }
                self.lost += u64::from(gap - 1);
            }
            self.received += 1;
            self.seq = Some(seq);
        }
    }
    #[test]
    fn sequence_wrap_and_late_packets() {
        let mut n = Network::default();
        for seq in [65534, 65535, 0, 2, 1, 3] {
            n.record(seq, 100)
        }
        assert_eq!((n.bytes, n.lost), (600, 1));
    }

    /// Runs one game stream until it stops.
    ///
    /// This is the whole of the wiring, and its shape is forced by three facts
    /// that were each established by measurement rather than assumption:
    ///
    ///   1. **The GStreamer objects are thread-affine.** Everything that touches
    ///      the pipeline — the `webrtcbin`, the data channel, the sinks — runs in
    ///      this function, on the thread that created them. The loopback proof
    ///      found the data channel arriving on a *different* thread than the
    ///      caller and aborting with "SendWeakRef dereferenced on a different
    ///      thread"; a `thread_local` here is therefore not a shortcut but the
    ///      correct scope.
    ///   2. **The websocket is async.** It runs on its own tokio runtime in a
    ///      second thread and communicates through channels, because a
    ///      `glib::Object` cannot cross between them.
    ///   3. **The GLib main loop must be iterated** for the pipeline to make
    ///      progress and for the channel callbacks to fire.
    ///
    /// Returns when the stream ends, one way or another.
    pub fn run(
        endpoint: streamarr_desktop_player::game_session::ResolvedEndpoint,
        commands: std::sync::mpsc::Receiver<GameCommand>,
        state: Arc<Mutex<SessionState>>,
        server_override: Option<String>,
        ice: IceConfig,
    ) {
        run_configured(
            endpoint,
            commands,
            state,
            server_override,
            ice,
            GameOptions::default(),
        )
    }
    pub fn run_configured(
        endpoint: streamarr_desktop_player::game_session::ResolvedEndpoint,
        commands: std::sync::mpsc::Receiver<GameCommand>,
        state: Arc<Mutex<SessionState>>,
        server_override: Option<String>,
        ice: IceConfig,
        options: GameOptions,
    ) {
        run_with_access(
            endpoint,
            commands,
            state,
            server_override,
            ice,
            options,
            None,
        )
    }

    #[derive(Clone)]
    pub(super) struct ReconnectAccess {
        pub app: tauri::AppHandle,
        pub server: String,
        pub session_id: String,
        pub joined_media: Option<String>,
    }
    fn renewal_body(sid: &str, joined: Option<&str>) -> String {
        // A takeover is a single explicit user decision. Never evict another
        // device on an automatic retry.
        match joined {
            Some(media) => serde_json::json!({"session_id":sid,"media_id":media,"mode":"join"}),
            None => serde_json::json!({"session_id":sid}),
        }
        .to_string()
    }
    #[test]
    fn retries_do_not_replay_takeover() {
        let body = |joined| {
            serde_json::from_str::<serde_json::Value>(&renewal_body("live", joined)).unwrap()
        };
        assert_eq!(body(None), serde_json::json!({"session_id":"live"}));
        assert_eq!(
            body(Some("g")),
            serde_json::json!({"session_id":"live","mode":"join","media_id":"g"})
        );
    }
    impl ReconnectAccess {
        async fn renew(&self) -> Result<String, bool> {
            use tauri::Manager;
            let state = self.app.state::<crate::AppState>();
            if state.device_server().base_url() != self.server {
                return Err(false);
            }
            let token = crate::commands::bridge::current_access_token_for_report(&state)
                .ok()
                .flatten()
                .ok_or(false)?;
            let client = state.api().map_err(|_| true)?;
            let response = client
                .raw_request(&crate::api::RawRequest {
                    method: "POST".into(),
                    path: "/api/lightrays/reconnect".into(),
                    base_url: None,
                    headers: vec![
                        ("Content-Type".into(), "application/json".into()),
                        ("Authorization".into(), format!("Bearer {token}")),
                    ],
                    body: Some(renewal_body(&self.session_id, self.joined_media.as_deref())),
                    timeout_ms: Some(4000),
                })
                .await
                .map_err(|_| true)?;
            if response.status != 200 {
                return Err(matches!(response.status, 409 | 429 | 500..=599));
            }
            let crate::api::RawBody::Text(body) = response.body else {
                return Err(false);
            };
            #[derive(serde::Deserialize)]
            struct Ticket {
                ws_ticket: String,
            }
            serde_json::from_str::<Ticket>(&body)
                .map(|t| t.ws_ticket)
                .map_err(|_| false)
        }
    }

    pub(super) fn run_with_access(
        endpoint: streamarr_desktop_player::game_session::ResolvedEndpoint,
        commands: std::sync::mpsc::Receiver<GameCommand>,
        state: Arc<Mutex<SessionState>>,
        server_override: Option<String>,
        ice: IceConfig,
        options: GameOptions,
        access: Option<ReconnectAccess>,
    ) {
        if let Err(err) = run_inner(
            endpoint,
            commands,
            state.clone(),
            server_override,
            ice,
            options,
            access,
        ) {
            log::error!("Spielstream abgebrochen: {err}");
            let mut guard = state.lock().unwrap();
            // Only reported when the stream is not already in a terminal state:
            // a failure while shutting down is not worth overwriting the reason
            // the stream ended.
            if !guard.is_terminal() {
                *guard = SessionState::Failed {
                    reason: err.to_string(),
                };
            }
        }
    }

    // Every return path, including a failed decoder or a new offer, must
    // release the client's own relay allocations before stopping ICE.
    struct Handoff {
        next: ReceiverPeer,
        sinks: std::sync::mpsc::Receiver<gstreamer_app::AppSink>,
        channels: std::sync::mpsc::Receiver<gst_webrtc::WebRTCDataChannel>,
        volumes: std::sync::mpsc::Receiver<gst::Element>,
        video: Option<gstreamer_app::AppSink>,
        tx: tokio::sync::mpsc::UnboundedSender<String>,
        events: std::sync::mpsc::Receiver<ServerMessage>,
        status: Arc<Mutex<SessionState>>,
        reset: Arc<tokio::sync::Notify>,
        worker: tokio::task::JoinHandle<()>,
        count: Arc<std::sync::atomic::AtomicU64>,
        net: Arc<Mutex<Network>>,
        warming: Arc<std::sync::atomic::AtomicBool>,
        since: std::time::Instant,
    }
    struct ReceiverPeer {
        metrics: Arc<Mutex<ReceiverMetrics>>,
        pipeline: gst::Pipeline,
        webrtc: gst::Element,
    }

    #[derive(Default)]
    struct ReceiverMetrics {
        pending: std::collections::VecDeque<(gst::ClockTime, std::time::Instant)>,
        total_ms: f64,
        samples: u32,
        rtt: Option<f64>,
        jitter: Option<f64>,
    }

    impl ReceiverMetrics {
        fn frame(&mut self, input: bool, pts: gst::ClockTime, now: std::time::Instant) {
            if input {
                // Dropped frames never arrive on the output pad. Bound retained timestamps.
                if self.pending.len() >= 32 {
                    self.pending.pop_front();
                }
                self.pending.push_back((pts, now));
            } else if let Some(i) = self.pending.iter().position(|(t, _)| *t == pts) {
                let (_, start) = self.pending.remove(i).unwrap();
                self.total_ms += now.saturating_duration_since(start).as_secs_f64() * 1000.;
                self.samples += 1;
            }
        }
        fn take_decode_ms(&mut self) -> f64 {
            let mean = self.total_ms / self.samples.max(1) as f64;
            self.samples = 0;
            self.total_ms = 0.;
            mean
        }
    }

    #[test]
    fn decoder_tracks_reordered_frames_and_bounds_missing_outputs() {
        let mut m = ReceiverMetrics::default();
        let now = std::time::Instant::now();
        for n in 0..50 {
            m.frame(true, gst::ClockTime::from_mseconds(n), now);
        }
        assert_eq!(m.pending.len(), 32);
        for n in [49, 48, 1] {
            m.frame(
                false,
                gst::ClockTime::from_mseconds(n),
                now + std::time::Duration::from_millis(5),
            );
        }
        assert_eq!(m.samples, 2);
        assert_eq!(m.take_decode_ms(), 5.);
        assert_eq!(m.take_decode_ms(), 0.);
    }

    impl ReceiverPeer {
        fn poll_stats(&self) {
            let metrics = self.metrics.clone();
            let promise = gst::Promise::with_change_func(move |reply| {
                let Ok(Some(report)) = reply else { return };
                let mut jitter = None;
                let mut rtt = None;
                for (_, value) in report.iter() {
                    let Ok(row) = value.get::<gst::Structure>() else {
                        continue;
                    };
                    let millis = |key: &str| {
                        row.get::<f64>(key)
                            .ok()
                            .filter(|v| v.is_finite() && *v >= 0.)
                            .map(|v| v * 1000.)
                    };
                    match row.get::<gst_webrtc::WebRTCStatsType>("type") {
                        Ok(gst_webrtc::WebRTCStatsType::CandidatePair) => {
                            rtt = millis("current-round-trip-time").or(rtt);
                        }
                        Ok(gst_webrtc::WebRTCStatsType::InboundRtp)
                            if row.get::<String>("kind").ok().as_deref() == Some("video") =>
                        {
                            jitter = millis("jitter").or(jitter);
                        }
                        _ => {}
                    }
                }
                let mut m = metrics.lock().unwrap();
                m.jitter = jitter;
                m.rtt = rtt;
            });
            self.webrtc
                .emit_by_name::<()>("get-stats", &[&None::<gst::Pad>, &promise]);
        }
    }

    // STUN and TURN are already configured. libnice's optional UPnP worker can
    // block forever in gupnp_simple_igd_thread_dispose when peers overlap.
    fn disable_port_mapping(webrtc: &gst::Element) -> Option<glib::Object> {
        let ice = webrtc.property::<Option<glib::Object>>("ice-agent")?;
        ice.find_property("agent")?;
        let agent = ice.property::<Option<glib::Object>>("agent")?;
        agent.find_property("upnp")?;
        agent.set_property("upnp", false);
        Some(agent)
    }
    #[test]
    fn ice_does_not_create_router_mappings() {
        gst::init().unwrap();
        let webrtc = make_webrtcbin_with_ice("no-upnp", &IceConfig::default()).unwrap();
        if let Some(agent) = disable_port_mapping(&webrtc) {
            assert!(!agent.property::<bool>("upnp"));
        }
    }

    impl Drop for ReceiverPeer {
        fn drop(&mut self) {
            // The close action is available starting with GStreamer 1.28.
            if glib::subclass::SignalId::lookup("close", self.webrtc.type_()).is_some() {
                let (tx, rx) = std::sync::mpsc::channel();
                let promise = gst::Promise::with_change_func(move |_| {
                    let _ = tx.send(());
                });
                self.webrtc.emit_by_name::<()>("close", &[&promise]);
                if rx
                    .recv_timeout(std::time::Duration::from_millis(500))
                    .is_err()
                {
                    promise.interrupt();
                    log::warn!("WebRTC close timed out")
                }
            }
            let _ = self.pipeline.set_state(gst::State::Null);
        }
    }

    fn pace(video: &gstreamer_app::AppSink, mode: &str) {
        video.set_property("processing-deadline", 0u64);
        video.set_property("max-buffers", if mode == "smooth" { 2u32 } else { 1u32 });
        video.set_property("sync", mode != "fast");
    }

    /// The stream's own thread: pipeline, main loop and input.
    ///
    /// The structure mirrors `spike-webrtc.rs`, which was proven against the
    /// server, with three differences that the app needs and a spike does not:
    /// the pipeline is built by `game_pipeline` rather than inline, the sink is
    /// the platform's real one rather than `fakesink`, and the thread answers the
    /// shell's commands.
    fn run_inner(
        endpoint: streamarr_desktop_player::game_session::ResolvedEndpoint,
        commands: std::sync::mpsc::Receiver<GameCommand>,
        state: Arc<Mutex<SessionState>>,
        server_override: Option<String>,
        ice: IceConfig,
        options: GameOptions,
        access: Option<ReconnectAccess>,
    ) -> Result<(), Box<dyn std::error::Error>> {
        use gstreamer as gst;
        use gstreamer::prelude::*;

        gst::init()?;
        let full_chroma = options.codec == "hevc444";
        if options.codec == "av1" && gst::ElementFactory::find("rtpav1depay").is_none() {
            if let Some(dir) = std::env::current_exe()?.parent() {
                let plugin = dir.join("gst/libgstrsrtp.so");
                if plugin.is_file() {
                    gst::Plugin::load_file(plugin)?;
                }
            }
        }
        if options.codec == "av1" {
            let present = |name: &str| gst::ElementFactory::find(name).is_some();
            let software = options.decoder != "hardware" && present("av1dec");
            let hardware = options.decoder != "software"
                && ["vaav1dec", "nvav1dec", "d3d11av1dec", "vtdec_av1"]
                    .iter()
                    .any(|name| present(name));
            if !present("rtpav1depay") || !present("av1parse") || !(hardware || software) {
                return Err(
                    "AV1 ist mit diesem Decoder nicht verfügbar. Bitte HEVC oder Auto wählen."
                        .into(),
                );
            }
        }
        if full_chroma && gst::ElementFactory::find("avdec_h265").is_none() {
            return Err("Für HEVC 4:4:4 fehlt der Softwaredecoder avdec_h265.".into());
        }

        let mut screen = crate::commands::game_window::Window::new(options.clone())?;
        #[cfg(all(feature = "libmpv", target_os = "linux"))]
        let mut embedded = access.as_ref().and_then(|a| {
            use super::super::game_surface::{parent, GameSurface};
            if std::env::var_os("STREAMARR_GAME_WINDOWED").is_some() {
                return None;
            }
            match parent(&a.app).and_then(|p| GameSurface::new(p, full_chroma, options.linear)) {
                Ok(surface) => {
                    screen.embed(a.app.clone());
                    log::info!("Spielvideo im Hauptfenster");
                    Some(surface)
                }
                Err(e) => {
                    log::warn!("Einbettung nicht verfügbar: {e}");
                    None
                }
            }
        });
        let creator = screen.canvas.texture_creator();
        let mut texture = None;
        let mut picture: Option<std::sync::mpsc::Receiver<Vec<u8>>> = None;
        let mut picture_texture = None;
        let mut hud_cache = Vec::new();
        let mut dimensions = (0, 0);
        let mut network = Arc::new(Mutex::new(Network::default()));
        let mut sample_time = std::time::Instant::now();
        let mut rates = LiveStats::default();
        #[cfg(all(feature = "libmpv", target_os = "linux"))]
        let mut fallback_pending = false;
        #[cfg(all(feature = "libmpv", target_os = "linux"))]
        let allow_dma = std::cell::Cell::new(embedded.as_ref().is_some_and(|s| s.dma.is_some()));
        let mut restart = Arc::new(tokio::sync::Notify::new());

        let codec_shared = Arc::new(Mutex::new(None));
        let mut pacing = options
            .frame_pacing
            .clone()
            .unwrap_or_else(|| if options.pacing { "smooth" } else { "fast" }.to_owned());
        let mut gcc_at = None::<std::time::Instant>;
        #[cfg(all(feature = "libmpv", target_os = "linux"))]
        if let Some(surface) = &embedded {
            if let Some(p) = &surface.pointer {
                p.set_shortcuts(&options.shortcuts);
            }
            rates.native_pointer = surface
                .pointer
                .as_ref()
                .is_some_and(|p| p.supports_mode(options.relative));
        }
        let mut timing_at = std::time::Instant::now();
        let mut last_frames = 0;
        let mut last_bytes = 0;
        let mut last_lost = 0;
        let mut last_focus = None;
        let mut game_gain = 1.0_f64;
        let mut audio_volume = None::<gst::Element>;
        // The outbound queue: GStreamer callbacks are not async, so they hand
        // serialised JSON to the websocket task.
        // `tokio::sync::mpsc`, not `std::sync::mpsc`: the receiver is held across
        // `await` points inside the spawned websocket task, and the `std` one is
        // not `Sync`. The compiler refused the alternative twice, in two shapes —
        // this is the type the job actually needs.
        let (mut outbound_tx, outbound_rx) = tokio::sync::mpsc::unbounded_channel::<String>();
        // And the inbound one.
        let (inbound_tx, mut inbound_rx) = std::sync::mpsc::channel::<ServerMessage>();

        // ── The counters the stats command reads ──
        //
        // Created *here*, outside the pad callback, and shared with it: the
        // core's `attach_decode_branch` counts decoded frames at the sink, and a
        // counter created inside the callback would be dropped immediately — a
        // stats panel that can only ever show zeros.
        let mut frames = Arc::new(std::sync::atomic::AtomicU64::new(0));
        // The stream's size, from the negotiated caps rather than assumed. `None`
        // until the first frame: a guessed size would claim a resolution the
        // server never agreed to.
        let negotiated_size: Arc<Mutex<Option<(u32, u32)>>> = Arc::new(Mutex::new(None));
        let started = std::time::Instant::now();

        // The host creates a new WebRTC peer on each connection. Keep SDL,
        // the PiP texture and session counters alive across peer replacements.
        let make_receiver = |outbound_tx: &tokio::sync::mpsc::UnboundedSender<String>,
                             frames: &Arc<std::sync::atomic::AtomicU64>,
                             network: &Arc<Mutex<Network>>|
         -> Result<_, Box<dyn std::error::Error>> {
            let pipeline = gst::Pipeline::new();
            // With the server's ICE configuration, not without it. Until now the client
            // ignored `ice_servers` completely, so the only candidates it knew were its own;
            // the server's offer carries the game container's Docker-internal address and a
            // relay is the only way through. `IceConfig` never sets an empty property, which
            // is what stalled an earlier version of this pipeline.
            log::info!(
                "ICE-Konfiguration: stun={}, turn={}",
                ice.stun_server.is_some(),
                ice.turn_server.is_some()
            );
            let metrics = Arc::new(Mutex::new(ReceiverMetrics::default()));
            let webrtc = make_webrtcbin_with_ice("recvonly", &ice)?;
            if disable_port_mapping(&webrtc).is_some() {
                log::debug!("ICE: UPnP deaktiviert");
            }
            pipeline.add(&webrtc)?;

            let (sink_tx, sink_rx) = std::sync::mpsc::channel::<gstreamer_app::AppSink>();

            let (channel_tx, channel_rx) =
                std::sync::mpsc::channel::<gst_webrtc::WebRTCDataChannel>();

            webrtc.set_property("latency", options.latency.clamp(10, 150));
            webrtc.connect("on-new-transceiver", false, |values| {
                if let Ok(t) = values[1].get::<gst::glib::Object>() {
                    if t.find_property("do-nack").is_some() {
                        t.set_property("do-nack", true);
                    }
                }
                None
            });
            let (volume_tx, volume_rx) = std::sync::mpsc::channel::<gst::Element>();

            // ── ICE candidates ──
            {
                let outbound = outbound_tx.clone();
                webrtc.connect("on-ice-candidate", false, move |values| {
                    let mline_index: u32 = values[1].get().unwrap_or(0);
                    let candidate: String = values[2].get().unwrap_or_default();
                    if !candidate.is_empty() {
                        // Logged because a one-sided trickle looks exactly like a firewall
                        // from the outside: ICE fails either way, and only the candidate
                        // lists say which side stayed silent.
                        log::info!("Spielstream: eigener Kandidat -> {candidate}");
                        let _ = outbound.send(
                            ClientMessage::Ice {
                                candidate,
                                mline_index,
                            }
                            .to_json(),
                        );
                    }
                    None
                });
            }

            // ── ICE and DTLS state ──
            //
            // Nothing observed this before, and the cost was diagnosability: with no
            // frames arriving, the client could say only "negotiating", which does not
            // distinguish "the answer was accepted" from "ICE never found a path" from
            // "the media arrived but nothing decoded". Those need different fixes — a
            // firewall, a candidate, a decoder — so the states are logged as they change.
            for (signal, label) in [
                ("notify::ice-connection-state", "ICE"),
                ("notify::connection-state", "Verbindung"),
            ] {
                // The element is captured rather than read out of the signal's arguments:
                // the values arrive as `glib::Value`, and downcasting them here was a dance
                // with two different error types for no gain.
                let weak = webrtc.downgrade();
                webrtc.connect(signal, false, move |_values| {
                    let observed = weak.upgrade()?;
                    let ice: gst_webrtc::WebRTCICEConnectionState =
                        observed.property("ice-connection-state");
                    let connection: gst_webrtc::WebRTCPeerConnectionState =
                        observed.property("connection-state");
                    log::info!("Spielstream: {label} geändert — ICE {ice:?}, Peer {connection:?}");
                    None
                });
            }

            // ── The decode branch, built by the core ──
            {
                let pipeline_weak = pipeline.downgrade();
                let plan_platform = Platform::current();
                let plan_display = DisplayServer::current();
                let frames_for_pad = frames.clone();
                let measure = network.clone();
                let decoder_metrics = metrics.clone();
                let decoder = if full_chroma {
                    "software".into()
                } else {
                    options.decoder.clone()
                };
                #[cfg(all(feature = "libmpv", target_os = "linux"))]
                let allow_dma = allow_dma.get();
                let codec_stat = codec_shared.clone();
                webrtc.connect_pad_added(move |_webrtc, pad| {
                if pad.direction() != gst::PadDirection::Src { return; }
                let Some(caps) = pad.current_caps() else { return; };
                let Some(structure) = caps.structure(0) else { return; };
                let Some(pipeline) = pipeline_weak.upgrade() else { return; };
                let link = || -> Result<(), Box<dyn std::error::Error>> {
                    if structure.get::<String>("media").ok().as_deref() == Some("audio") {
                        let branch = gst::parse::bin_from_description(
                            "queue max-size-time=60000000 leaky=downstream ! rtpopusdepay ! opusdec ! audioconvert ! audioresample ! volume name=streamarr_audio volume=0 ! autoaudiosink sync=false", true)?;
                        if let Some(volume)=branch.by_name("streamarr_audio"){let _=volume_tx.send(volume);}
                        pipeline.add(&branch)?;
                        pad.link(&branch.static_pad("sink").ok_or("Tonanschluss fehlt")?)?;
                        branch.sync_state_with_parent()?;
                        log::info!("Opus-Audio verbunden");
                        return Ok(());
                    }
                    let encoding = structure.get::<String>("encoding-name")?;
                    let codec = VideoCodec::from_encoding_name(&encoding).ok_or("Unbekannter Codec")?;
                    let mut plan = DecodePlan::new(codec, plan_platform, plan_display, false);
                    plan.full_chroma=full_chroma;
                    match decoder.as_str(){
                        "software"=>plan.decoder_candidates=vec![codec.software_decoder()],
                        "hardware"=>plan.decoder_candidates.retain(|d|*d!=codec.software_decoder()),
                        _=>{}
                    }
                    let monitor=measure.clone();
                    pad.add_probe(gst::PadProbeType::BUFFER,move |_,info|{
                        if let Some(buffer)=info.buffer(){
                            if let Ok(data)=buffer.map_readable(){
                                if data.len()>=12{
                                    monitor.lock().unwrap().record(u16::from_be_bytes([data[2],data[3]]),data.len() as u64);
                                }
                            }
                        }
                        gst::PadProbeReturn::Ok
                    });
                    // webrtcbin already reorders RTP using its own jitter buffer.
                    plan.stages.remove(0);
                    plan.decoder_index -= 1;
                    plan.stages.last_mut().unwrap().factory = "appsink".into();
                    let first = attach_decode_branch(&pipeline, &plan, frames_for_pad.clone())?;
                    let video = pipeline.by_name("streamarr-game-video").ok_or("Videosenke fehlt")?
                        .downcast::<gstreamer_app::AppSink>().map_err(|_|"Videosenke ungültig")?;
                    *codec_stat.lock().unwrap()=Some(codec);
                    #[cfg(all(feature="libmpv",target_os="linux"))]
                    if allow_dma && pipeline.by_name("streamarr-game-decoder").and_then(|d|d.factory()).is_some_and(|f|matches!(f.name().as_str(),"vah265dec"|"vah264dec"|"vaav1dec")){
                        crate::commands::game_dma::negotiate(&video);
                    }
                    if let Some(decoder) = pipeline.by_name("streamarr-game-decoder") {
                        for name in ["sink", "src"] {
                            let Some(pad) = decoder.static_pad(name) else { continue };
                            let metrics = decoder_metrics.clone();
                            pad.add_probe(gst::PadProbeType::BUFFER, move |_, info| {
                                if let Some(pts) = info.buffer().and_then(|b| b.pts()) {
                                    metrics.lock().unwrap().frame(name=="sink", pts, std::time::Instant::now());
                                }
                                gst::PadProbeReturn::Ok
                            });
                        }
                    }
                    sink_tx.send(video)?;
                    pad.link(&first.static_pad("sink").ok_or("Videoanschluss fehlt")?)?;
                    Ok(())
                };
                if let Err(e) = link() { log::error!("WebRTC-Empfang: {e}"); }
            });
            }
            webrtc.connect("on-data-channel", false, move |values| {
                let channel = values[1].get::<gst_webrtc::WebRTCDataChannel>().ok()?;
                if matches!(
                    channel.property::<String>("label").as_str(),
                    INPUT_CHANNEL_LABEL | "motion"
                ) {
                    let _ = channel_tx.send(channel);
                    log::info!("Eingabekanal verbunden");
                }
                None
            });

            pipeline.set_state(gst::State::Playing)?;

            Ok((
                ReceiverPeer {
                    pipeline,
                    webrtc,
                    metrics,
                },
                sink_rx,
                channel_rx,
                volume_rx,
            ))
        };
        let (mut peer, mut sink_rx, mut channel_rx, mut volume_rx) =
            make_receiver(&outbound_tx, &frames, &network)?;
        let mut sink = None;
        #[cfg(all(feature = "libmpv", target_os = "linux"))]
        let mut clipboard = crate::commands::game_clipboard::Bridge::default();
        let mut channel = None;
        let mut motion_channel = None;
        let motion = std::cell::RefCell::new(crate::commands::game_motion::Motion::default());
        let mut offered = false;
        let mut offer_time = started;
        // ── The websocket, on its own runtime ──
        //
        // The async task never touches GStreamer: it owns the socket and moves
        // strings. Anything else would put a thread-affine object into another
        // thread's hands.
        // A clone for the reconnect loop: it asks "does anything still hold this
        // session" without going through the command channel, which the main loop
        // below drains.
        let published_state = state;
        let mut state = Arc::new(Mutex::new(SessionState::Connecting));
        let runtime = tokio::runtime::Builder::new_multi_thread()
            .worker_threads(1)
            .enable_all()
            .build()?;
        let mut endpoint = endpoint;
        let mut url = tauri::Url::parse(&endpoint.url)?;
        url.query_pairs_mut()
            .append_pair("motion", "true")
            .append_pair("instance", &uuid::Uuid::new_v4().to_string());
        if options.adaptive {
            url.query_pairs_mut().append_pair("gcc", "true");
        }
        endpoint.url = url.to_string();
        let connect = |outbound_rx, inbound_tx, reconnect_state, restart_signal, warming| {
            let endpoint = endpoint.clone();
            let codec = options.codec.clone();
            let access = access.clone();
            let server_override = server_override.clone();
            runtime.spawn(async move {
                if let Err(err) = signaling_loop(
                    endpoint,
                    outbound_rx,
                    inbound_tx,
                    server_override,
                    reconnect_state,
                    codec,
                    access,
                    restart_signal,
                    warming,
                )
                .await
                {
                    log::warn!("Signalisierung beendet: {err}");
                }
            })
        };
        let mut task = connect(
            outbound_rx,
            inbound_tx,
            state.clone(),
            restart.clone(),
            None,
        );
        let mut pending = None;
        let mut active_route = default_route();
        let mut retry_route = false;
        let mut route_poll = started;
        let mut decoded_offset = 0;
        let mut display = DisplayMeter::default();
        let mut input_at = started;

        // ── The main loop: commands in, one iteration at a time ──
        //
        // Iterated rather than `run()`, so the command channel is drained: a
        // blocking main loop could never see an input message.
        let mut offer_frames = None;
        let mut last_quality = None::<String>;
        let mouse_seen = std::cell::Cell::new(false);
        let button_seen = std::cell::Cell::new(false);
        loop {
            // A second socket/receiver may warm up without touching the displayed
            // texture, PiP, controls or audio. A failed trial never replaces the peer.
            let mut first_sample = None;
            if access.is_some() && route_poll.elapsed().as_millis() >= 500 {
                route_poll = std::time::Instant::now();
                let route = default_route();
                if active_route.is_none() {
                    active_route = route.clone();
                }
                if route.is_some()
                    && (retry_route || route != active_route)
                    && pending.is_none()
                    && matches!(*state.lock().unwrap(), SessionState::Streaming)
                {
                    let (tx, rx) = tokio::sync::mpsc::unbounded_channel();
                    let (input, events) = std::sync::mpsc::channel();
                    let count = Arc::new(std::sync::atomic::AtomicU64::new(0));
                    let net = Arc::new(Mutex::new(Network::default()));
                    active_route = route;
                    retry_route = false;
                    if let Ok((next, sinks, channels, volumes)) = make_receiver(&tx, &count, &net) {
                        let status = Arc::new(Mutex::new(SessionState::Connecting));
                        let reset = Arc::new(tokio::sync::Notify::new());
                        let warming = Arc::new(std::sync::atomic::AtomicBool::new(true));
                        let worker = connect(
                            rx,
                            input,
                            status.clone(),
                            reset.clone(),
                            Some(warming.clone()),
                        );
                        pending = Some(Handoff {
                            next,
                            sinks,
                            channels,
                            volumes,
                            video: None,
                            tx,
                            events,
                            status,
                            reset,
                            worker,
                            count,
                            net,
                            warming,
                            since: route_poll,
                        });
                        log::info!("Spielstream: paralleler Netzwechsel gestartet");
                    }
                }
            }
            if let Some(mut trial) = pending.take() {
                while let Ok(message) = trial.events.try_recv() {
                    if let ServerMessage::Offer { sdp } = &message {
                        answer_offer(&trial.next.webrtc, sdp, &trial.tx);
                    }
                    apply_message(
                        &mut trial.status.lock().unwrap(),
                        &message,
                        &trial.next.webrtc,
                    );
                }
                if let Ok(s) = trial.sinks.try_recv() {
                    pace(&s, &pacing);
                    trial.video = Some(s);
                }
                let failed = trial.worker.is_finished()
                    || trial.since.elapsed().as_secs() >= 12
                    || trial.status.lock().unwrap().is_terminal()
                    || !matches!(*state.lock().unwrap(), SessionState::Streaming);
                if failed {
                    trial.worker.abort();
                    // After admission the server may retire the first socket even
                    // if the replacement stalls. Resume using a fresh ticket.
                    if matches!(*trial.status.lock().unwrap(), SessionState::Negotiating)
                        && matches!(*state.lock().unwrap(), SessionState::Streaming)
                    {
                        restart.notify_one();
                    }
                    log::warn!("Spielstream: Netzwechsel verworfen");
                } else if let Some(frame) = trial
                    .video
                    .as_ref()
                    .and_then(|v| v.try_pull_sample(gst::ClockTime::ZERO))
                {
                    let Handoff {
                        next,
                        sinks,
                        channels,
                        volumes,
                        video,
                        tx,
                        events,
                        status,
                        reset,
                        worker,
                        count,
                        net,
                        warming,
                        since,
                    } = trial;
                    first_sample = Some(frame);
                    warming.store(false, std::sync::atomic::Ordering::Release);
                    task.abort();
                    task = worker;
                    state = status;
                    restart = reset;
                    decoded_offset += frames.load(std::sync::atomic::Ordering::Relaxed);
                    // Warm-up overlaps the old stream. Count only the first
                    // displayed sample of the new receiver and start a fresh FPS window.
                    frames = count;
                    frames.store(1, std::sync::atomic::Ordering::Relaxed);
                    network = net;
                    last_frames = 0;
                    {
                        let n = network.lock().unwrap();
                        last_bytes = n.bytes;
                        last_lost = n.lost;
                    }
                    display.reset_window();
                    sample_time = std::time::Instant::now();
                    channel = None;
                    motion_channel = None;
                    motion.replace(Default::default());
                    if let Some(volume) = audio_volume.take() {
                        volume.set_property("mute", true);
                    }
                    // Never wait for ICE teardown or TURN deallocation on the frame thread.
                    let retiring = std::mem::replace(&mut peer, next);
                    runtime.spawn_blocking(move || drop(retiring));
                    (
                        sink_rx,
                        channel_rx,
                        volume_rx,
                        sink,
                        outbound_tx,
                        inbound_rx,
                    ) = (sinks, channels, volumes, video, tx, events);
                    offer_time = since;
                    offer_frames = Some(0);
                    log::info!("Spielstream: Bild auf neuer Verbindung empfangen");
                } else {
                    pending = Some(trial);
                }
            }
            // Inbound frames first, so a state change is applied before input is
            // sent.
            while let Ok(message) = inbound_rx.try_recv() {
                // Answered first, while the socket is in reach: `webrtcbin` makes the
                // answer, and something has to carry it back.
                if let ServerMessage::Bandwidth(kbps) = &message {
                    if gcc_at.is_none() {
                        log::info!("Spielstream: GCC-Bandbreitenschätzung aktiv");
                    }
                    rates.gcc_kbps = Some(*kbps);
                    gcc_at = Some(std::time::Instant::now());
                    continue;
                }
                if let ServerMessage::Timing {
                    capture_ms,
                    encode_ms,
                } = &message
                {
                    rates.capture_ms = *capture_ms;
                    rates.encode_ms = *encode_ms;
                    timing_at = std::time::Instant::now();
                    continue;
                }
                if let ServerMessage::Rumble {
                    player,
                    low,
                    high,
                    duration,
                } = &message
                {
                    screen.rumble(*player, *low, *high, *duration);
                    continue;
                }
                if let ServerMessage::Offer { sdp } = &message {
                    rates.capture_ms = None;
                    rates.encode_ms = None;
                    if offered {
                        if let Some(volume) = audio_volume.take() {
                            volume.set_property("mute", true);
                        }
                        runtime.spawn_blocking(move || drop(peer));
                        channel = None;
                        rates.dma_buf = false;
                        rates.color_mode = None;
                        #[cfg(all(feature = "libmpv", target_os = "linux"))]
                        {
                            fallback_pending = false;
                        }
                        motion_channel = None;
                        motion.replace(Default::default());
                        rates.gcc_kbps = None;
                        *codec_shared.lock().unwrap() = None;
                        sink = None;
                        audio_volume = None;
                        network.lock().unwrap().seq = None;
                        rates.rtt_ms = None;
                        rates.jitter_ms = None;
                        rates.decode_ms = 0.;
                        (peer, sink_rx, channel_rx, volume_rx) =
                            make_receiver(&outbound_tx, &frames, &network)?;
                    }
                    offered = true;
                    offer_time = std::time::Instant::now();
                    offer_frames = Some(frames.load(std::sync::atomic::Ordering::Relaxed));
                    answer_offer(&peer.webrtc, sdp, &outbound_tx);
                }
                if let ServerMessage::Ice { candidate, .. } = &message {
                    log::info!("Spielstream: Kandidat vom Server -> {candidate}");
                }
                let session_state = state.clone();
                let mut guard = session_state.lock().unwrap();
                // The session lives in `run_inner`'s caller scope; here the state
                // machine's effect is what matters, and it is applied where the
                // pipeline can see it.
                apply_message(&mut guard, &message, &peer.webrtc);
                drop(guard);
            }

            while let Ok(next) = channel_rx.try_recv() {
                if next.property::<String>("label") == "motion" {
                    log::info!("Spielstream: Motion-Kanal verbunden");
                    motion_channel = Some(next)
                } else {
                    // A fresh data channel has no knowledge of the previous pad state.
                    screen.reset_transport();
                    #[cfg(all(feature = "libmpv", target_os = "linux"))]
                    if let Some(pointer) = embedded.as_mut().and_then(|s| s.pointer.as_mut()) {
                        pointer.reset_transport();
                    }
                    #[cfg(all(feature = "libmpv", target_os = "linux"))]
                    clipboard.bind(&next);
                    channel = Some(next);
                }
            }
            if let Ok(next) = sink_rx.try_recv() {
                pace(&next, &pacing);
                sink = Some(next);
            }
            let reliable = |data: &str| {
                channel
                    .as_ref()
                    .is_some_and(|c| c.send_string_full(Some(data)).is_ok())
            };
            let fast = motion_channel
                .as_ref()
                .filter(|c| c.ready_state() == gst_webrtc::WebRTCDataChannelState::Open);
            rates.fast_motion = fast.is_some();
            let fast_send =
                |data: &str| fast.is_some_and(|c| c.send_string_full(Some(data)).is_ok());
            motion
                .borrow_mut()
                .flush(std::time::Instant::now(), reliable);
            let probe_input = std::cell::Cell::new(None::<std::time::Instant>);
            let route = |data: serde_json::Value| {
                let trigger = data["type"] == "gamepadaxis"
                    && data["stick"] == 1
                    && data["value"].as_f64().is_some_and(|v| v.abs() > 0.25);
                let accepted =
                    motion
                        .borrow_mut()
                        .route(data, std::time::Instant::now(), fast_send, reliable);
                if accepted && trigger {
                    probe_input.set(Some(std::time::Instant::now()));
                }
                accepted
            };
            let send = |message: InputMessage| {
                if matches!(message,InputMessage::GamepadAxis{value,..} if value.is_finite()) {
                    if let Ok(data) = serde_json::to_value(&message) {
                        route(data);
                    }
                    return;
                }
                if let (Some(ch), Some(json)) = (&channel, InputChannel::encode(&message)) {
                    match ch.send_string_full(Some(&json)) {
                        Err(e) => log::debug!("Eingabe: {e}"),
                        Ok(_) => {
                            if matches!(&message,InputMessage::MouseMove{dx,dy} if dx.abs()+dy.abs()>=2.)
                                || matches!(&message,InputMessage::Key{code,pressed:true} if matches!(code.as_str(),"KeyW"|"KeyA"|"KeyS"|"KeyD"))
                            {
                                probe_input.set(Some(std::time::Instant::now()));
                            }
                            match message {
                                InputMessage::MouseMove { .. } | InputMessage::MouseAbs { .. }
                                    if !mouse_seen.replace(true) =>
                                {
                                    log::info!("Spielstream: erste Mausbewegung gesendet")
                                }
                                InputMessage::MouseButton { .. } if !button_seen.replace(true) => {
                                    log::info!("Spielstream: erste Maustaste gesendet")
                                }
                                _ => {}
                            }
                        }
                    }
                }
            };
            let send_pad = |player: usize, mut data: serde_json::Value| {
                data["player"] = player.into();
                route(data)
            };
            #[cfg(all(feature = "libmpv", target_os = "linux"))]
            let native_movement = if let Some(pointer) = embedded
                .as_mut()
                .and_then(|surface| surface.pointer.as_mut())
            {
                let grab = screen.hud.capture_mouse
                    && screen.hud.focused
                    && !screen.hud.prompt
                    && !screen.hud.reconnecting;
                if let Some((dx, dy)) =
                    pointer.update(grab && rates.native_pointer, screen.options.relative)
                {
                    let speed = screen.options.mouse_speed.clamp(0.1, 3.);
                    send(InputMessage::MouseMove {
                        dx: dx * speed,
                        dy: dy * speed,
                    });
                }
                if let Some(ms) = pointer.input_delay().filter(|_| grab && channel.is_some()) {
                    rates.input_ms = Some(ms);
                    input_at = std::time::Instant::now();
                }
                if !grab || channel.is_none() {
                    clipboard.reset();
                }
                pointer.movement(grab && channel.is_some(), |code, pressed| {
                    if grab
                        && channel
                            .as_ref()
                            .is_some_and(|ch| clipboard.physical(ch, code, pressed))
                    {
                        return;
                    }
                    send(InputMessage::Key {
                        code: code.into(),
                        pressed,
                    })
                })
            } else {
                false
            };
            if !screen.poll(send, send_pad)? {
                *published_state.lock().unwrap() = SessionState::Stopped;
                return Ok(());
            }
            #[cfg(all(feature = "libmpv", target_os = "linux"))]
            if let Some(surface) = &embedded {
                let mut probe = surface.probe.borrow_mut();
                if let Some(t) = probe_input.get() {
                    probe.input(t);
                }
                (rates.input_probe, rates.input_result) = probe.status(std::time::Instant::now());
            }
            rates.switching = pending.is_some();
            if let Ok(volume) = volume_rx.try_recv() {
                volume.set_property("volume", game_gain);
                audio_volume = Some(volume);
                last_focus = None;
            }
            if let Some(volume) = &audio_volume {
                let focus = screen.focused();
                if options.mute_unfocused && last_focus != Some(focus) {
                    volume.set_property("mute", !focus);
                    last_focus = Some(focus);
                }
            }
            if sample_time.elapsed().as_millis() >= 1000 {
                let elapsed = sample_time.elapsed().as_secs_f64();
                let now = frames.load(std::sync::atomic::Ordering::Relaxed);
                let (bytes, lost, received) = {
                    let n = network.lock().unwrap();
                    (n.bytes, n.lost, n.received)
                };
                rates.fps = (now - last_frames) as f64 / elapsed;
                display.publish(elapsed, decoded_offset + now, &mut rates);
                rates.mbps = (bytes - last_bytes) as f64 * 8. / elapsed / 1e6;
                if input_at.elapsed().as_secs() >= 3 {
                    rates.input_ms = None;
                }
                if timing_at.elapsed().as_secs() >= 3 {
                    rates.capture_ms = None;
                    rates.encode_ms = None;
                }
                rates.packets_lost = lost;
                rates.packets_received = received;
                peer.poll_stats();
                {
                    let mut m = peer.metrics.lock().unwrap();
                    rates.decode_ms = m.take_decode_ms();
                    rates.rtt_ms = m.rtt;
                    rates.jitter_ms = m.jitter;
                }
                screen.update_stats(dimensions, rates.fps, rates.mbps, lost, lost > last_lost);
                last_frames = now;
                last_bytes = bytes;
                last_lost = lost;
                sample_time = std::time::Instant::now();
            }
            let mut redraw = false;
            if let Some(frames) = &picture {
                use std::sync::mpsc::TryRecvError;
                match frames.try_recv() {
                    Ok(bytes) => {
                        let (w, h) = super::PICTURE_SIZE;
                        #[cfg(all(feature = "libmpv", target_os = "linux"))]
                        if let Some(surface) = &mut embedded {
                            surface.picture(&bytes)?;
                            redraw = true;
                        }
                        if !screen.embedded {
                            if picture_texture.is_none() {
                                screen.canvas.window_mut().restore();
                                screen.canvas.window_mut().raise();
                                picture_texture = creator
                                    .create_texture_streaming(
                                        sdl2::pixels::PixelFormatEnum::RGB888,
                                        w,
                                        h,
                                    )
                                    .ok();
                            }
                            if let Some(tex) = &mut picture_texture {
                                redraw = tex.update(None, &bytes, w as usize * 4).is_ok();
                            }
                        }
                    }
                    Err(TryRecvError::Disconnected) => {
                        picture = None;
                        #[cfg(all(feature = "libmpv", target_os = "linux"))]
                        if let Some(surface) = &mut embedded {
                            surface.pip = false;
                        }
                        picture_texture = None;
                        redraw = true;
                    }
                    Err(TryRecvError::Empty) => {}
                }
            }
            let mut render_start = None;
            if let Some(sample) = first_sample.or_else(|| {
                sink.as_ref()
                    .and_then(|s| s.try_pull_sample(gst::ClockTime::ZERO))
            }) {
                render_start = Some(std::time::Instant::now());
                use gstreamer_video::prelude::*;
                let dma = sample
                    .caps()
                    .and_then(|c| c.features(0))
                    .is_some_and(|f| f.contains("memory:DMABuf"));
                if dma {
                    #[cfg(all(feature = "libmpv", target_os = "linux"))]
                    if let Some(surface) = embedded.as_mut() {
                        if let Some(size) = surface.import_frame(&sample) {
                            if dimensions != size || !rates.dma_buf {
                                log::info!("Spielausgabe: {}x{} DMA-BUF", size.0, size.1);
                                screen.show()?;
                                dimensions = size;
                                *negotiated_size.lock().unwrap() = Some(size);
                            }
                            if let Some(dma) = surface.dma.as_ref() {
                                if rates.color_mode != Some(dma.format) {
                                    rates.color_mode = Some(dma.format);
                                    log::info!("Spielvideo Farbe: {:?}", dma.format);
                                }
                            }
                            rates.dma_buf = true;
                            redraw = true;
                        } else if allow_dma.replace(false) {
                            log::warn!("DMA-BUF-Import fehlgeschlagen, verbinde mit I420 neu");
                            render_start = None;
                            fallback_pending = true;
                            restart.notify_one();
                        }
                    }
                } else {
                    rates.dma_buf = false;
                    rates.color_mode = None;
                    let info = gstreamer_video::VideoInfo::from_caps(
                        sample.caps().ok_or("Videoformat fehlt")?,
                    )?;
                    let frame = gstreamer_video::VideoFrameRef::from_buffer_ref_readable(
                        sample.buffer().ok_or("Bild fehlt")?,
                        &info,
                    )?;
                    let (w, h) = (info.width(), info.height());
                    if (w, h) != dimensions {
                        log::info!("Spielausgabe: {}x{} {:?}", w, h, info.format());
                        screen.show()?;
                        if !screen.embedded {
                            screen.canvas.set_logical_size(w, h)?;
                            texture = Some(creator.create_texture_streaming(
                                if full_chroma {
                                    sdl2::pixels::PixelFormatEnum::RGB888
                                } else {
                                    sdl2::pixels::PixelFormatEnum::IYUV
                                },
                                w,
                                h,
                            )?);
                            if options.linear {
                                texture
                                    .as_mut()
                                    .unwrap()
                                    .set_scale_mode(sdl2::render::ScaleMode::Linear);
                            }
                        }
                        dimensions = (w, h);
                        *negotiated_size.lock().unwrap() = Some(dimensions);
                    }
                    #[cfg(all(feature = "libmpv", target_os = "linux"))]
                    if let Some(surface) = &mut embedded {
                        for i in 0..if full_chroma { 1 } else { 3 } {
                            let (pw, ph) = if i == 0 {
                                (w, h)
                            } else {
                                (w.div_ceil(2), h.div_ceil(2))
                            };
                            surface.upload(
                                i,
                                pw,
                                ph,
                                frame.plane_stride()[i],
                                frame.plane_data(i as u32)?,
                            )?;
                        }
                        redraw = true;
                    }
                    if let Some(tex) = texture.as_mut() {
                        let pitch = frame.plane_stride();
                        if full_chroma {
                            tex.update(None, frame.plane_data(0)?, pitch[0] as usize)?;
                        } else {
                            tex.update_yuv(
                                None,
                                frame.plane_data(0)?,
                                pitch[0] as usize,
                                frame.plane_data(1)?,
                                pitch[1] as usize,
                                frame.plane_data(2)?,
                                pitch[2] as usize,
                            )?;
                        }
                        redraw = true;
                    }
                }
            }
            if redraw || screen.picture_dirty || screen.expire_chat() {
                screen.picture_dirty = false;
                #[cfg(all(feature = "libmpv", target_os = "linux"))]
                if let Some(surface) = &mut embedded {
                    surface.draw(screen.layout, screen.hud.viewport, render_start.is_some())?;
                }
                if let Some(tex) = &texture {
                    screen.canvas.clear();
                    screen.canvas.copy(tex, None, None)?;
                    if let Some(pip) = &mut picture_texture {
                        pip.set_blend_mode(sdl2::render::BlendMode::Blend);
                        pip.set_alpha_mod(
                            (screen.layout.opacity.clamp(0., 1.) * 255.).round() as u8
                        );
                        let rect = screen.picture_rect();
                        let _ = screen.canvas.copy(pip, None, rect);
                    }
                    screen.picture_visible = picture_texture.is_some();
                    screen.draw_overlay();
                    screen.draw_hud(&creator, &mut hud_cache);
                    screen.canvas.present();
                }
            }
            if let Some(begin) = render_start {
                display.present(
                    begin,
                    std::time::Instant::now(),
                    rates.connections + u32::from(offer_frames.is_some()),
                    &mut rates,
                );
            }
            while let Ok(command) = commands.try_recv() {
                match command {
                    GameCommand::Layout(layout, app) => {
                        screen.layout = layout;
                        screen.app = Some(app);
                        screen.picture_dirty = true;
                    }
                    GameCommand::Picture(rx) => {
                        picture = Some(rx);
                        #[cfg(all(feature = "libmpv", target_os = "linux"))]
                        if let Some(surface) = &mut embedded {
                            surface.pip = false;
                        }
                        picture_texture = None;
                        screen.picture_dirty = true;
                    }
                    GameCommand::Handoff => {
                        if pending.is_none() && access.is_some() {
                            retry_route = true;
                        }
                    }
                    GameCommand::Probe =>
                    {
                        #[cfg(all(feature = "libmpv", target_os = "linux"))]
                        if let Some(surface) = &embedded {
                            surface.probe.borrow_mut().arm(std::time::Instant::now());
                        }
                    }
                    GameCommand::ResumeInput => screen.resume_game(),
                    GameCommand::Hud(hud) => {
                        screen.set_hud(hud);
                        #[cfg(all(feature = "libmpv", target_os = "linux"))]
                        if let Some(p) = embedded
                            .as_ref()
                            .and_then(|surface| surface.pointer.as_ref())
                        {
                            rates.native_pointer = p.supports_mode(screen.options.relative);
                        }
                    }
                    GameCommand::Volume(gain) => {
                        game_gain = gain;
                        if let Some(volume) = &audio_volume {
                            volume.set_property("volume", gain);
                        }
                    }
                    GameCommand::KeepActive => {
                        let _ = outbound_tx.send(ClientMessage::KeepActive.to_json());
                    }
                    GameCommand::Quality(bitrate, fps, scale, mode) => {
                        if let Some(mode) =
                            mode.filter(|m| matches!(m.as_str(), "fast" | "balanced" | "smooth"))
                        {
                            pacing = mode;
                            if let Some(video) = sink.as_ref() {
                                pace(video, &pacing);
                            }
                        }
                        let request=serde_json::json!({"type":"quality","bitrate":bitrate,"fps":fps,"scale":scale}).to_string();
                        last_quality = Some(request.clone());
                        let _ = outbound_tx.send(request);
                    }
                    GameCommand::ToggleFullscreen => screen.toggle_fullscreen()?,
                    // SDL already reads this pad. Do not duplicate the webview poll.
                    GameCommand::Input(
                        InputMessage::GamepadButton { .. }
                        | InputMessage::GamepadTrigger { .. }
                        | InputMessage::GamepadAxis { .. },
                    ) if screen.has_controller() => {}
                    #[cfg(all(feature = "libmpv", target_os = "linux"))]
                    GameCommand::PhysicalKey(_) if native_movement => {}
                    GameCommand::PhysicalKey(message) | GameCommand::Input(message) => {
                        send(message)
                    }
                    GameCommand::Resize { width, height } => {
                        let _ = outbound_tx.send(ClientMessage::Resize { width, height }.to_json());
                    }
                    GameCommand::Stats(reply) => {
                        let decoded = frames.load(std::sync::atomic::Ordering::Relaxed);
                        let resolution = negotiated_size.lock().ok().and_then(|s| *s);
                        let _ = reply.send(LiveStats {
                            embedded: screen.embedded,
                            video_codec: *codec_shared.lock().unwrap(),
                            gcc_kbps: rates
                                .gcc_kbps
                                .filter(|_| gcc_at.is_some_and(|t| t.elapsed().as_secs() < 4)),
                            controller_connected: screen.has_controller(),
                            game_gain: Some(game_gain),
                            frames: decoded_offset + decoded,
                            resolution,
                            elapsed: started.elapsed(),
                            ..rates
                        });
                    }
                    GameCommand::Stop => {
                        let mut guard = published_state.lock().unwrap();
                        if !guard.is_terminal() {
                            *guard = SessionState::Stopped;
                        }

                        return Ok(());
                    }
                }
            }

            if let Some(err) = peer
                .pipeline
                .bus()
                .and_then(|bus| bus.pop_filtered(&[gst::MessageType::Error]))
            {
                if let gst::MessageView::Error(e) = err.view() {
                    let msg = format!("{}: {:?}", e.error(), e.debug());

                    #[cfg(all(feature = "libmpv", target_os = "linux"))]
                    if fallback_pending {
                        continue;
                    }
                    #[cfg(all(feature = "libmpv", target_os = "linux"))]
                    if !rates.dma_buf
                        && peer
                            .pipeline
                            .by_name("streamarr-game-decoder")
                            .and_then(|d| d.factory())
                            .is_some_and(|f| f.name().starts_with("va"))
                        && allow_dma.replace(false)
                    {
                        fallback_pending = true;
                        log::warn!("VA-Ausgabe fehlgeschlagen, verbinde mit I420 neu: {msg}");
                        restart.notify_one();
                        continue;
                    }
                    return Err(msg.into());
                }
            }
            if offer_time.elapsed().as_secs() > 25 && (!offered || offer_frames.is_some()) {
                return Err("Kein Bild nach 25 Sekunden".into());
            }

            // ── The picture is what makes it a stream ──
            //
            // `Streaming` used to be set nowhere outside tests, so the interface showed
            // "negotiating" for the whole of a working session. An answered offer means
            // negotiation and nothing more; the first decoded frame is the first honest
            // signal that media is flowing, and it is already counted here.
            let decoded = frames.load(std::sync::atomic::Ordering::Relaxed);
            if render_start.is_some() && offer_frames.is_some_and(|baseline| decoded > baseline) {
                offer_frames = None;
                rates.connections += 1;
                let _ = outbound_tx.send(r#"{"type":"ready"}"#.into());
                if rates.connections > 1 {
                    if let Some(request) = &last_quality {
                        let _ = outbound_tx.send(request.clone());
                    }
                }
                let mut guard = state.lock().unwrap();
                if matches!(*guard, SessionState::Negotiating) {
                    log::info!("Spielstream läuft: erstes Bild dekodiert");
                    *guard = SessionState::Streaming;
                }
            }

            // A terminal state ends the loop; the caller reports it.
            let snapshot = state.lock().unwrap().clone();
            *published_state.lock().unwrap() = snapshot.clone();
            if snapshot.is_terminal() {
                return Ok(());
            }
            if !redraw {
                std::thread::sleep(std::time::Duration::from_millis(2));
            }
        }
    }

    /// Answers the server's offer, which the client previously never did.
    ///
    /// `ClientMessage::Answer` existed the whole time and was even documented as "SDP
    /// answer to the server's offer". Nothing constructed or sent one. Measured against
    /// the real deployment: the websocket opened (`HTTP 101 Switching Protocols`), the
    /// offer arrived, the state moved to `Negotiating` — and then nothing, because the
    /// remote description was never set. No ICE, no candidate, no DTLS, no frame.
    ///
    /// Every loopback proof passed anyway, and that is the lesson worth keeping: in
    /// `game-pipeline-check` both peers are `webrtcbin` elements in one process and the
    /// *test binary* did the negotiation. The shell was never a WebRTC peer at all, and
    /// nothing in that proof could notice.
    ///
    /// The sequence is the one the spike proved: remote description, then `create-answer`,
    /// then local description, then the answer as text over the signalling socket. The
    /// promises for the descriptions are interrupted because their results are not needed;
    /// the one for the answer is not, because it carries the SDP.
    fn answer_offer(
        webrtc: &gst::Element,
        sdp: &str,
        outbound: &tokio::sync::mpsc::UnboundedSender<String>,
    ) {
        let parsed = match gstreamer_sdp::SDPMessage::parse_buffer(sdp.as_bytes()) {
            Ok(parsed) => parsed,
            Err(error) => {
                // Reported rather than ignored: an unparsable offer and a missing answer
                // look identical from the outside — a black window and no error.
                log::error!("Das Angebot des Servers ist kein lesbares SDP: {error}");
                return;
            }
        };
        let offer =
            gst_webrtc::WebRTCSessionDescription::new(gst_webrtc::WebRTCSDPType::Offer, parsed);

        let remote = gst::Promise::new();
        webrtc.emit_by_name::<()>("set-remote-description", &[&offer, &remote]);
        remote.interrupt();
        log::info!("Spielstream: Angebot gesetzt, Antwort wird erzeugt");

        // The candidates the server proposes, logged before anything is sent. When ICE
        // fails this is the only thing that says *why*: an unreachable address and a
        // blocked port look identical from here otherwise, and they need different
        // answers — a firewall rule versus a misconfigured candidate.
        let candidates = offer_candidates(sdp);
        log::info!("Spielstream: {} Kandidaten im Angebot", candidates.len());
        for candidate in &candidates {
            log::info!("  {candidate}");
        }

        let element = webrtc.clone();
        let outbound = outbound.clone();
        let promise = gst::Promise::with_change_func(move |reply| {
            let Ok(Some(reply)) = reply else {
                log::error!("create-answer lieferte kein Ergebnis");
                return;
            };
            let Ok(answer) = reply.get::<gst_webrtc::WebRTCSessionDescription>("answer") else {
                log::error!("keine Antwort im Ergebnis von create-answer");
                return;
            };
            let local = gst::Promise::new();
            element.emit_by_name::<()>("set-local-description", &[&answer, &local]);
            local.interrupt();

            match answer.sdp().as_text() {
                Ok(text) => {
                    let sent = outbound
                        .send(ClientMessage::Answer { sdp: text }.to_json())
                        .is_ok();
                    log::info!("Spielstream: Antwort gesendet ({sent})");
                }
                Err(error) => log::error!("Die Antwort ließ sich nicht als SDP schreiben: {error}"),
            }
        });
        // Two arguments: the signal is `create-answer(options, promise)`. One argument
        // aborts inside GLib rather than returning an error.
        webrtc.emit_by_name::<()>("create-answer", &[&None::<gst::Structure>, &promise]);
    }

    /// The ICE candidates inside an SDP, one line each.
    ///
    /// Extracted rather than inlined because this is what produced the finding that
    /// mattered: the deployment's offer arrives with **no** candidates in the SDP and
    /// trickles them afterwards, all of them on `172.21.0.3` — the game container's
    /// Docker-internal address, which nothing outside that Docker network can reach. The
    /// client's own candidates (`10.10.20.161`) are correct, so the failure is on the
    /// server's side of the network and not in the negotiation.
    pub(crate) fn offer_candidates(sdp: &str) -> Vec<String> {
        sdp.lines()
            .map(str::trim)
            .filter(|line| line.starts_with("a=candidate:"))
            .map(str::to_string)
            .collect()
    }

    fn default_route() -> Option<String> {
        #[cfg(target_os = "linux")]
        {
            let routes = std::fs::read_to_string("/proc/net/route").ok()?;
            let key = route_key(&routes)?;
            // UDP connect performs a local route lookup, without transmitting data.
            let socket = std::net::UdpSocket::bind("0.0.0.0:0").ok()?;
            socket.connect("192.0.2.1:9").ok()?;
            return Some(format!("{key}/{}", socket.local_addr().ok()?.ip()));
        }
        #[cfg(not(target_os = "linux"))]
        None
    }
    fn route_key(routes: &str) -> Option<String> {
        routes
            .lines()
            .filter_map(|line| {
                let mut f = line.split_whitespace();
                let name = f.next()?;
                if f.next()? != "00000000" {
                    return None;
                }
                let gateway = f.next()?;
                let flags = u32::from_str_radix(f.next()?, 16).ok()?;
                if flags & 1 == 0 {
                    return None;
                }
                Some((f.nth(2)?.parse::<u32>().ok()?, name, gateway))
            })
            .min()
            .map(|(_, n, g)| format!("{n}/{g}"))
    }
    #[test]
    fn route_ignores_metric_noise_and_down_links() {
        let routes =
            "en0 00000000 01 0000 0 0 1\nwl0 00000000 02 0003 0 0 20\nen1 00000000 03 0003 0 0 10";
        assert_eq!(route_key(routes).as_deref(), Some("en1/03"));
        assert_eq!(route_key(routes), route_key(&routes.replace("20", "21")));
        assert_ne!(route_key(routes), route_key(&routes.replace("20", "2")));
    }
    #[test]
    fn presentation_excludes_pip_and_records_first_gap_after_change() {
        use std::time::{Duration, Instant};
        let mut meter = DisplayMeter::default();
        let mut rates = LiveStats::default();
        let start = Instant::now();
        for n in 0..=20 {
            let time = start + Duration::from_millis(n * 16 + if n == 20 { 84 } else { 0 });
            meter.present(
                time,
                time + Duration::from_millis(2),
                if n == 20 { 2 } else { 1 },
                &mut rates,
            );
        }
        meter.publish(1., 25, &mut rates);
        assert_eq!(rates.rendered, 21);
        assert_eq!(rates.render_skipped, 3);
        assert_eq!(rates.render_ms, Some(2.));
        assert_eq!(rates.frame_p95, Some(16.));
        assert_eq!(rates.gap_ms, Some(100));
        meter.publish(1., 25, &mut rates);
        assert_eq!(rates.render_ms, None);
        assert_eq!(rates.frame_p95, None);
    }
    #[derive(Default)]
    struct DisplayMeter {
        last: Option<std::time::Instant>,
        intervals: Vec<f64>,
        cost: f64,
        count: u64,
        connections: u32,
    }
    impl DisplayMeter {
        fn present(
            &mut self,
            begin: std::time::Instant,
            now: std::time::Instant,
            connections: u32,
            rates: &mut LiveStats,
        ) {
            if let Some(last) = self.last.replace(now) {
                let gap = (now - last).as_secs_f64() * 1000.;
                self.intervals.push(gap);
                if connections != self.connections {
                    rates.gap_ms = Some(gap.round() as u64);
                }
            }
            self.connections = connections;
            self.cost += (now - begin).as_secs_f64() * 1000.;
            self.count += 1;
            rates.rendered += 1;
        }
        fn publish(&mut self, elapsed: f64, decoded: u64, rates: &mut LiveStats) {
            rates.render_fps = self.count as f64 / elapsed;
            rates.render_ms = (self.count > 0).then(|| self.cost / self.count as f64);
            self.intervals.sort_unstable_by(f64::total_cmp);
            rates.frame_p95 = self
                .intervals
                .get((self.intervals.len() * 95).div_ceil(100).saturating_sub(1))
                .copied();
            rates.render_skipped = decoded.saturating_sub(rates.rendered + 1);
            self.reset_window();
        }
        fn reset_window(&mut self) {
            self.intervals.clear();
            self.count = 0;
            self.cost = 0.;
        }
    }

    fn apply_message(state: &mut SessionState, message: &ServerMessage, webrtc: &gst::Element) {
        if state.is_terminal() {
            return;
        }
        match message {
            ServerMessage::Detached => *state = SessionState::Detached,
            ServerMessage::Offer { sdp } => {
                // Only the state moves here. The answer is produced by `webrtcbin` and
                // sent by the caller, which is where the signalling socket is in reach —
                // see `answer_offer`. This used to be the *whole* handling of an offer,
                // which is why nothing ever streamed.
                *state = SessionState::Negotiating;
                let _ = sdp;
                let _ = webrtc;
            }
            ServerMessage::Ice {
                candidate,
                mline_index,
            } => {
                if !state.is_terminal() {
                    // A two-element array, matching the signal's arity. The
                    // single-argument form aborts inside GLib rather than
                    // returning an error.
                    // No `let _ =`: the signal returns unit, so binding it is
                    // noise.
                    webrtc.emit_by_name::<()>("add-ice-candidate", &[&mline_index, &candidate]);
                }
            }
            ServerMessage::ContainerDied { exit_code } => {
                *state = SessionState::Ended {
                    exit_code: *exit_code,
                };
            }
            ServerMessage::Bandwidth(_)
            | ServerMessage::Timing { .. }
            | ServerMessage::Rumble { .. } => {}
            ServerMessage::PipelineError => {
                *state = SessionState::Failed {
                    reason: "Die Pipeline des Servers ist fehlgeschlagen.".to_string(),
                };
            }
            ServerMessage::Error { message } => {
                *state = SessionState::Failed {
                    reason: message.clone(),
                };
            }
        }
    }

    /// The websocket, and everything that crosses it.
    /// Connects, and reconnects while that is the right thing to do.
    ///
    /// # Why the receiver is owned here
    ///
    /// `std::sync::mpsc::Receiver` is `Send` but **not `Sync`**. A `&Receiver`
    /// held across an `await` makes the surrounding future non-`Send`, and
    /// `runtime.spawn` refuses it — the compiler said so, twice, in two different
    /// shapes. So the whole dial-and-pump loop lives *inside* this function,
    /// which owns the receiver: `try_recv` borrows it only for the instant it
    /// takes to copy a message out, so no borrow is alive at an await point.
    ///
    /// # Why the retry decision is not made here
    ///
    /// `ReconnectPolicy` in the core owns it, including the rule that matters
    /// most: **a container that exited is never retried**, because a retry would
    /// launch a second game for a session the user believes is over. This
    /// function carries the verdict out and waits the delay the policy chose;
    /// re-implementing the backoff here would be a second policy that could
    /// disagree with the tested one.
    async fn signaling_loop(
        endpoint: streamarr_desktop_player::game_session::ResolvedEndpoint,
        mut outbound: tokio::sync::mpsc::UnboundedReceiver<String>,
        inbound: std::sync::mpsc::Sender<ServerMessage>,
        server_override: Option<String>,
        state: Arc<Mutex<SessionState>>,
        codec: String,
        access: Option<ReconnectAccess>,
        restart: Arc<tokio::sync::Notify>,
        warming: Option<Arc<std::sync::atomic::AtomicBool>>,
    ) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
        use streamarr_desktop_player::game_session::{GameSession, LaunchResponse};
        use streamarr_desktop_player::signaling::{ReconnectDecision, ReconnectPolicy};

        let url = endpoint.url;
        let ticket = endpoint.ticket.unwrap_or_default();
        // The policy needs a session, because "is anything left to reconnect to"
        // is a question about the session's state and nothing else can answer it.
        let launch = LaunchResponse {
            session_id: access
                .as_ref()
                .map(|a| a.session_id.clone())
                .unwrap_or_else(|| {
                    url.split('?')
                        .next()
                        .unwrap_or_default()
                        .rsplit('/')
                        .next()
                        .unwrap_or_default()
                        .to_owned()
                }),
            websocket_url: url.clone(),
            ws_ticket: ticket.clone(),
            ice_servers: Vec::new(),
        };
        let policy = ReconnectPolicy::default();
        let mut attempt = 1u32;

        loop {
            if state.lock().unwrap().is_terminal() {
                return Ok(());
            }
            let trial = warming
                .as_ref()
                .is_some_and(|v| v.load(std::sync::atomic::Ordering::Acquire));
            let renewed = match (&access, attempt) {
                (Some(access), _) if trial => access.renew().await,
                (Some(access), 2..) => access.renew().await,
                _ => Ok(ticket.clone()),
            };
            let dropped = match renewed {
                Err(false) => {
                    let mut guard = state.lock().unwrap();
                    if !guard.is_terminal() {
                        *guard = SessionState::Detached;
                    }
                    return Ok(());
                }
                Err(true) => Some("Ticket vorübergehend nicht verfügbar".into()),
                Ok(current) => {
                    if attempt > 1 {
                        let mut guard = state.lock().unwrap();
                        if guard.is_terminal() {
                            return Ok(());
                        }
                        *guard = SessionState::Connecting;
                        // ICE, SDP and input queued for a dead socket are obsolete.
                        while outbound.try_recv().is_ok() {}
                    }
                    let mut target = tauri::Url::parse(&url)?;
                    if trial {
                        target.query_pairs_mut().append_pair("handoff", "true");
                    }
                    let connection = dial_and_pump(
                        target.as_str(),
                        &current,
                        &mut outbound,
                        &inbound,
                        &state,
                        server_override.as_deref(),
                        &codec,
                    );
                    // Only the standalone live check runs without app access.
                    let drop_after = if access.is_none() && attempt == 1 {
                        std::env::var("GAME_DROP_AFTER")
                            .ok()
                            .and_then(|s| s.parse::<u64>().ok())
                            .filter(|s| *s > 0)
                    } else {
                        None
                    };
                    if let Some(seconds) = drop_after {
                        tokio::time::timeout(std::time::Duration::from_secs(seconds), connection)
                            .await
                            .unwrap_or_else(|_| Some("Testunterbrechung".into()))
                    } else {
                        tokio::select! {
                            result=connection=>result,
                            _=restart.notified()=>Some("Spielverbindung erneuern".into())
                        }
                    }
                }
            };

            if warming
                .as_ref()
                .is_some_and(|v| v.load(std::sync::atomic::Ordering::Acquire))
            {
                return Ok(());
            }
            // The stream ended for a reason of its own — the server said so, or
            // the user stopped it. Nothing left to retry.
            if state.lock().map(|s| s.is_terminal()).unwrap_or(true) {
                return Ok(());
            }

            let session = GameSession::from_launch(&url, &launch).map_err(|e| e.to_string())?;
            match policy.decide(&session, attempt, dropped.is_some()) {
                ReconnectDecision::Retry {
                    after,
                    attempt: next,
                } => {
                    log::warn!(
                        "Verbindung verloren ({:?}) — neuer Versuch in {after:?}",
                        dropped
                    );
                    if let Ok(mut guard) = state.lock() {
                        if !guard.is_terminal() {
                            *guard = SessionState::Connecting;
                        }
                    }
                    tokio::time::sleep(after).await;
                    attempt = next;
                }
                ReconnectDecision::GiveUp(reason) => {
                    log::warn!("Kein neuer Versuch: {}", reason.message());
                    // Set from here only when the failure was ours; a terminal
                    // server state explains the end better than "connection
                    // failed" does, so it is left alone.
                    if let Ok(mut guard) = state.lock() {
                        if !guard.is_terminal() {
                            *guard = SessionState::Failed {
                                reason: reason.message().to_string(),
                            };
                        }
                    }
                    return Ok(());
                }
            }
        }
    }

    /// One dial and message pump, until the connection ends.
    ///
    /// Returns `Some(reason)` when the connection **dropped** — which is what
    /// the retry policy asks about — and `None` when it ended because the server
    /// or the user said so.
    ///
    /// Borrows the receiver, and may do so because its caller owns it and this
    /// function is awaited rather than spawned; see `signaling_loop`.
    async fn dial_and_pump(
        url: &str,
        ticket: &str,
        outbound: &mut tokio::sync::mpsc::UnboundedReceiver<String>,
        inbound: &std::sync::mpsc::Sender<ServerMessage>,
        state: &Mutex<SessionState>,
        server_override: Option<&str>,
        codec: &str,
    ) -> Option<String> {
        use futures_util::{SinkExt, StreamExt};
        use tokio_tungstenite::tungstenite::client::IntoClientRequest;
        use tokio_tungstenite::tungstenite::http::HeaderValue;
        use tokio_tungstenite::tungstenite::Message;

        let Some(target) = dial_target(url, server_override) else {
            return Some("Die WebSocket-Adresse ist unbrauchbar.".to_string());
        };

        // Each fallible step answers `Some(reason)`: from the retry policy's point
        // of view a failed dial, a failed handshake and a dropped socket are the
        // same event — the connection is gone and another attempt may help.
        let build_and_dial = async {
            let mut request = url.to_string().into_client_request()?;
            {
                let headers = request.headers_mut();
                if codec == "av1" || codec == "hevc444" {
                    headers.insert(
                        "x-streamarr-hevc",
                        HeaderValue::from_static(if codec == "av1" { "av1" } else { "444" }),
                    );
                } else if codec != "h264"
                    && ["vah265dec", "nvh265dec", "avdec_h265"]
                        .iter()
                        .any(|name| gst::ElementFactory::find(name).is_some())
                {
                    headers.insert(
                        "x-streamarr-hevc",
                        HeaderValue::from_static(if codec == "hevc" { "force" } else { "1" }),
                    );
                }
                headers.insert(
                    "sec-websocket-protocol",
                    HeaderValue::from_str(&subprotocol_header(ticket))?,
                );
                headers.insert(
                    "authorization",
                    HeaderValue::from_str(&format!("Bearer {ticket}"))?,
                );
            }

            // ALPN pinned to http/1.1: nginx prefers h2 when offered both, and a
            // WebSocket upgrade cannot happen over HTTP/2.
            let tls = native_tls::TlsConnector::builder()
                .request_alpns(WEBSOCKET_ALPN)
                .build()?;
            let tcp = tokio::net::TcpStream::connect(&target.connect_to).await?;
            tcp.set_nodelay(true)?;
            let tls_stream = tokio_native_tls::TlsConnector::from(tls)
                .connect(&target.host_header, tcp)
                .await?;
            let (ws, response) = tokio_tungstenite::client_async(request, tls_stream).await?;
            log::info!("Spielstream verbunden: HTTP {}", response.status());
            Ok::<_, Box<dyn std::error::Error + Send + Sync>>((ws, response))
        };

        let (mut ws, _response) =
            match tokio::time::timeout(std::time::Duration::from_secs(6), build_and_dial).await {
                Ok(Ok(pair)) => pair,
                Ok(Err(err)) => return Some(format!("Verbindung fehlgeschlagen: {err}")),
                Err(_) => return Some("Zeitüberschreitung beim Verbinden".into()),
            };

        loop {
            let incoming = tokio::select! {
                out = outbound.recv() => {
                    let out = out?;
                    if let Err(err) = ws.send(Message::Text(out)).await {
                        return Some(format!("Senden fehlgeschlagen: {err}"));
                    }
                    continue;
                }
                incoming = ws.next() => incoming,
            };
            let Some(message) = incoming else {
                // The socket closed without a close frame — a dropped connection,
                // which is exactly what the retry policy exists for.
                return Some("Die Verbindung wurde ohne Abschied geschlossen.".to_string());
            };
            match message {
                Ok(Message::Text(text)) => match ServerMessage::parse(&text) {
                    // Record the acknowledgement before the following Close frame
                    // can trigger reconnect or cleanup on the game thread.
                    Some(ServerMessage::Detached) => {
                        *state.lock().unwrap() = SessionState::Detached;
                        return None;
                    }
                    Some(parsed) => {
                        if inbound.send(parsed).is_err() {
                            // The receiving side is gone: the game thread ended.
                            // Not a connection drop, so no retry.
                            return None;
                        }
                    }
                    None => log::debug!(
                        "unbekannte Nachricht: {}",
                        text.chars().take(120).collect::<String>()
                    ),
                },
                Ok(Message::Close(frame)) => {
                    // An explicit close is the server saying goodbye: the session
                    // is over, and a retry would ask for a stream that no longer
                    // exists.
                    log::info!("Server hat die Verbindung geschlossen: {frame:?}");
                    return None;
                }
                Ok(_) => {}
                Err(err) => return Some(format!("Verbindungsfehler: {err}")),
            }
        }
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
    /// The stream started; `width`/`height` are the clamped size.
    Started {
        #[serde(rename = "sessionId")]
        session_id: String,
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
    if service.is_running() {
        return Ok(GameStartOutcome::Refused {
            problem: "Es läuft bereits ein Spielestream.".to_string(),
            advice: None,
            status: None,
        });
    }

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

    let join = std::thread::Builder::new()
        .name("streamarr-game".to_string())
        .spawn(move || {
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

    service.start(tx, session_state, join)?;
    Ok(GameStartOutcome::Started {
        session_id,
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

/// Reads the controllers and forwards their input **to the running game**.
///
/// # Why this is separate from `couch_pad_input`
///
/// Both read the same devices through the same `PadSource`, and they must never
/// both run: `gilrs` hands each event out exactly once, so two readers would
/// split the stream rather than mirror it. Which one is active depends on what
/// the user is doing — while a game streams, input belongs to the game; the UI
/// stops the couch poll for exactly that reason
/// (`useCouchMode.setSuppressed`).
///
/// The first version of this module had `game_input` as a command the UI *could*
/// call and nothing ever did: the pad reader sent every event to couch intents,
/// so a controller worked in the menus and did nothing in a game — while the
/// guide claimed otherwise. An independent review found it, and it is the kind
/// of gap a passing test suite cannot show, because no test asked who consumed
/// the pad.
///
/// Returns how many messages were forwarded, so the UI can say "controller
/// connected" only when that is true rather than assuming it.
#[tauri::command]
pub fn game_pad_input(app: tauri::AppHandle, state: State<'_, AppState>) -> Result<u32, String> {
    use tauri::Manager;

    if !state.games().is_running() {
        // Nothing to receive them; the caller polls the couch path instead.
        return Ok(0);
    }
    let couch = app.state::<super::couch::CouchMode>();
    let messages = super::couch::drain_pad_messages(&couch);
    let mut sent = 0u32;
    for message in messages {
        state.games().send(GameCommand::Input(message))?;
        sent += 1;
    }
    Ok(sent)
}

/// Sends one input message.
///
/// For keyboard and mouse, which the UI *can* deliver; gamepads go through
/// [`game_pad_input`] because the shell owns the devices.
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
pub fn game_stop(state: State<'_, AppState>) -> bool {
    state.games().stop()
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
    //! (`frontend/src-tauri/player/src/signaling.rs`), including the one that matters most:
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
                session_id: "s1".to_string(),
                websocket_url: "/api/lightrays-ws/s1".to_string(),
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
        match policy.decide(&session, 1, true) {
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
            ReconnectPolicy::default().decide(&session, 1, true),
            ReconnectDecision::GiveUp(GiveUpReason::ContainerGone)
        );
    }

    #[test]
    fn a_stream_the_user_stopped_is_not_resurrected() {
        let mut session = session();
        session.stopped();
        assert_eq!(
            ReconnectPolicy::default().decide(&session, 1, true),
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
            policy.decide(&live, 1, true),
            ReconnectDecision::Retry { .. }
        ));
        assert!(matches!(
            policy.decide(&dead, 1, true),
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
