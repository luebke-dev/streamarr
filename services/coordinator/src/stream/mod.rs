//! StreamSession — GStreamer Wayland compositor + WebRTC pipeline.
//!
//! Manages the headless Smithay Wayland compositor (waylanddisplaysrc) and
//! bridges frames to a WebRTC pipeline with hardware H.264 encoding.
//!
//! All Python/PyO3 code has been removed — callbacks go through
//! `tokio::sync::mpsc` channels instead of Python callables.

pub(crate) mod broadcast;
pub(crate) mod gesture;
pub(crate) mod preview;
pub(crate) mod pulse;
pub(crate) mod webrtc;

use crate::input;
use crate::pipeline::encoder::VideoPreference;

use glib::prelude::*;
use gstreamer as gst;
use gstreamer::prelude::*;
use gstreamer_app as gst_app;
use gstreamer_sdp as gst_sdp;
use gstreamer_webrtc as gst_webrtc;

use parking_lot::Mutex;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Instant;
use tokio::sync::mpsc;

use crate::pipeline::video::{self, Plan};

// ─────────────────────────────────────────────────────────────────────────────
// Signaling messages (sent from GStreamer threads → async WS handler)
// ─────────────────────────────────────────────────────────────────────────────

pub enum SignalingMessage {
    SdpOffer(String),
    Bandwidth(u32),
    IceCandidate { mline_index: u32, candidate: String },
}

// ─────────────────────────────────────────────────────────────────────────────
// Lifecycle phase
// ─────────────────────────────────────────────────────────────────────────────

/// Lifecycle phase of a [`StreamSession`].
///
/// Transitions are linear: `Created -> CompositorRunning -> Streaming`.
/// `stop_webrtc_pipeline` moves `Streaming` back to `CompositorRunning`
/// for the reconnect-grace window; `stop` is a one-way trip to `Stopped`
/// from any state. Methods that depend on a particular phase reject
/// out-of-phase calls instead of corrupting the in-flight pipeline.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    Created,
    CompositorRunning,
    Streaming,
    Stopped,
}

// ─────────────────────────────────────────────────────────────────────────────
// StreamSession
// ─────────────────────────────────────────────────────────────────────────────

/// Resources owned by a running compositor pipeline. All fields here are
/// alive iff the session's `Phase` is `CompositorRunning` or `Streaming`;
/// a `None` `Option<Compositor>` therefore matches `Created` or `Stopped`
/// without needing a separate flag per element.
pub(crate) struct Compositor {
    pub(crate) pipeline: gst::Pipeline,
    pub(crate) element: Option<gst::Element>,
    /// Held for future live-caps updates; currently the encoder pipeline
    /// is rebuilt around a fresh capsfilter so this isn't read at runtime.
    #[allow(dead_code)]
    pub(crate) capsfilter: Option<gst::Element>,
    /// The compositor distributes frames to every attached encoder.
    pub(crate) sink: Option<gst_app::AppSink>,
    /// Wayland socket name (`wayland-0`, …) — already returned by
    /// `start_compositor` to the caller; cached on the struct so future
    /// code (env passthrough to spawned containers) can read it back.
    #[allow(dead_code)]
    pub(crate) wayland_display: String,
}

/// Resources owned by a running WebRTC pipeline. Alive iff `Phase` is
/// `Streaming`; teardown back to `CompositorRunning` clears this struct
/// without touching the compositor.
pub(crate) struct Webrtc {
    output_size: (u32, u32),
    rtt: crate::pipeline::timing::PeerRtt,
    pub(crate) pipeline: gst::Pipeline,
    pub(crate) webrtcbin: gst::Element,
    pub(crate) subscription: crate::pipeline::bridge::Subscription,
}

pub(crate) struct SessionInner {
    pub(crate) phase: Phase,
    // Configuration
    pub(crate) xdg_runtime_dir: String,
    pub(crate) render_node: String,
    // Stream/encode resolution — what the encoder produces and the
    // browser receives. Updated by `change_resolution` via videoscale,
    // so the live stream can match the browser window without forcing
    // the wayland compositor (and the game it hosts) to renegotiate.
    pub(crate) width: u32,
    pub(crate) height: u32,
    // Compositor / virtual display resolution — fixed for the lifetime
    // of the session at whatever size was passed to `start_compositor`.
    // Sending a live wayland configure to the game container causes
    // long stalls (~45 s of frozen output) on most games because they
    // don't acknowledge the new size promptly; the game itself stays
    // at this resolution and videoscale bridges to `width`/`height`.
    pub(crate) compositor_width: u32,
    pub(crate) compositor_height: u32,
    pub(crate) fps: u32,

    // WebRTC config (stored for pipeline restart on resize)
    pub(crate) webrtc_bitrate_kbps: u32,
    webrtc_audio: Option<pulse::Endpoint>,
    pub(crate) webrtc_stun_server: String,
    pub(crate) webrtc_turn_server: String,

    // Pipeline state — grouped so the lifecycle can be expressed by which
    // of these is `Some(...)` instead of by a sprawling set of individual
    // Option<Element> fields. See [`Phase`] for the transition rules.
    pub(crate) compositor: Option<Compositor>,
    pub(crate) webrtc: Option<Webrtc>,
    /// Shared with the bridge thread so it can observe a stop request.
    /// Lives outside [`Webrtc`] because `start_webrtc` resets the flag
    /// before constructing the rest of the WebRTC state.
    pub(crate) bridge_stop: Arc<AtomicBool>,

    // Resize coalescing: a fullscreen toggle in the browser typically
    // produces several rapid resize messages (ResizeObserver fires per
    // animation frame). Without coalescing we tear down and rebuild the
    // entire WebRTC pipeline for every intermediate size and the cascade
    // never settles on a stable resolution. Track only the final desired
    // size and let the in-flight resize observe it when it finishes.
    pub(crate) resize_in_progress: bool,
    pub(crate) pending_target: Option<(u32, u32)>,

    // Channel to async WebSocket handler
    pub(crate) signaling_tx: Option<mpsc::UnboundedSender<SignalingMessage>>,

    /// Fires `true` when a pipeline bus posts ERROR/EOS (or a resize
    /// rebuild fails) so the async WS handler tears the session down
    /// instead of freezing on a black frame (R-M3/R-M4/R-M6).
    pub(crate) pipeline_error_tx: Option<tokio::sync::watch::Sender<bool>>,
    /// Stops the compositor bus-watch thread on teardown.
    pub(crate) compositor_watch_stop: Arc<AtomicBool>,

    video_preference: VideoPreference,
    gcc: bool,
    busy: bool,
    motion: bool,
    prefer_lan: bool,
    last_keyframe: Option<Instant>,
    packet_size: u32,
    audio_channels: u32,
    virtual_pad: Vec<crate::input::virtual_pad::Pad>,
    /// One UDP channel per player in a RetroArch session.
    pub(crate) gamepads: Vec<crate::input::gamepad::RemoteGamepad>,
    /// Analog deadzone from the player's gaming preferences, applied to
    /// every incoming axis value before it is sent to the container.
    pub(crate) gamepad_deadzone: f64,
}

fn unix_secs_now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

/// Default analog deadzone when the game does not declare one. Matches the
/// backend's `analog_deadzone` default so the two ends agree.
pub const DEFAULT_GAMEPAD_DEADZONE: f64 = 0.15;

// Per-peer budget across both transports. One busy controller cannot
// exhaust another player's allowance. Only accepted inputs reset idle time.
struct InputBudget {
    input_tokens: f64,
    input_rate: f64,
    input_last_refill: Instant,
}
impl InputBudget {
    fn new(input_rate: f64) -> Self {
        Self {
            input_tokens: input_rate,
            input_rate,
            input_last_refill: Instant::now(),
        }
    }

    fn allow(&mut self) -> bool {
        let now = Instant::now();
        let elapsed = now.duration_since(self.input_last_refill).as_secs_f64();
        self.input_last_refill = now;
        self.input_tokens = (self.input_tokens + elapsed * self.input_rate).min(self.input_rate);
        if self.input_tokens >= 1.0 {
            self.input_tokens -= 1.0;
            true
        } else {
            false
        }
    }
}

/// Route one raw input message from either transport (WebRTC data channel or
/// the WebSocket fallback) to its destination.
///
/// Gamepad messages become UDP packets to RetroArch's remote-gamepad port.
/// Everything else (key, mouse) becomes a GStreamer upstream event on the
/// compositor element.
///
/// Both transports call this so they cannot drift apart; previously each did
/// its own dispatch, which is how the data channel silently dropped gamepad
/// input while the WebSocket fallback accepted it.
///
/// The compositor call happens *outside* the lock: it pushes an upstream event
/// and the original data-channel path deliberately released the lock first to
/// avoid stalling GStreamer's signal threads. Gamepad handling stays under the
/// lock only because it is a non-blocking UDP send onto a cached socket.
fn dispatch(inner_arc: &Arc<Mutex<SessionInner>>, event: &serde_json::Value) {
    let is_gamepad = event["type"]
        .as_str()
        .is_some_and(input::is_gamepad_message);
    let mut inner = inner_arc.lock();
    if is_gamepad {
        let deadzone = inner.gamepad_deadzone;
        {
            let data = event;
            let player = data.get("player").and_then(|n| n.as_u64()).unwrap_or(0) as usize;
            if data["type"] == "gamepadtrigger" {
                use crate::input::gamepad::{GamepadEvent, RetroPadButton};
                if let (Some(index @ 0..=1), Some(value @ 0..=255)) =
                    (data["index"].as_u64(), data["value"].as_u64())
                {
                    if let Some(pad) = inner.virtual_pad.get_mut(player) {
                        pad.trigger(index == 1, value as u8);
                    } else if let Some(pad) = inner.gamepads.get_mut(player) {
                        // The network RetroPad only has digital L2/R2.
                        pad.apply(GamepadEvent::Button {
                            button: if index == 0 {
                                RetroPadButton::L2
                            } else {
                                RetroPadButton::R2
                            },
                            pressed: value >= 128,
                        });
                    }
                }
                return;
            }
            if let Some(event) = input::parse_gamepad_event(data, deadzone) {
                if let Some(pad) = inner.virtual_pad.get_mut(player) {
                    pad.apply(event);
                }
                if let Some(gp) = inner.gamepads.get_mut(player) {
                    gp.apply(event);
                }
            }
        }
        return;
    }

    let element = inner.compositor.as_ref().and_then(|c| c.element.clone());
    let (width, height) = (inner.compositor_width, inner.compositor_height);
    drop(inner);

    if let Some(el) = element {
        input::handle_input_event(&el, event, width, height);
    }
}

fn fit_output(w: u32, h: u32, bounds: Option<(u32, u32)>) -> (u32, u32) {
    let Some((x @ 64..=8192, y @ 64..=8192)) = bounds else {
        return (w, h);
    };
    let scale = (x as f64 / w as f64).min(y as f64 / h as f64).min(1.);
    let even = |n: u32| ((n as f64 * scale / 2.).round() as u32) * 2;
    (even(w).min(x & !1).max(2), even(h).min(y & !1).max(2))
}

#[test]
fn fits_peer_without_upscaling_or_cropping() {
    assert_eq!(fit_output(5120, 1440, Some((1920, 1080))), (1920, 540));
    assert_eq!(fit_output(1920, 1080, Some((2404, 1080))), (1920, 1080));
    assert_eq!(fit_output(2404, 1080, None), (2404, 1080));
}

/// High-performance streaming session managing compositor + WebRTC pipelines.
#[derive(Clone)]
pub struct StreamSession {
    timing: Arc<Mutex<crate::pipeline::timing::Timing>>,
    fps_limit: Arc<AtomicU64>,
    pub(crate) frames: crate::pipeline::bridge::Frames,
    routes: Arc<Mutex<crate::input::peers::Inputs>>,
    pub(crate) gesture: Arc<tokio::sync::Mutex<()>>,
    input_id: u64,
    input_budget: Arc<Mutex<InputBudget>>,
    input_activity: Arc<AtomicI64>,
    clipboard: Option<Arc<crate::input::clipboard::Clipboard>>,
    inputs: Option<Arc<Mutex<SessionInner>>>,
    lifecycle: Arc<Mutex<()>>,
    inner: Arc<Mutex<SessionInner>>,
}

impl StreamSession {
    pub fn new(
        xdg_runtime_dir: String,
        render_node: String,
        width: u32,
        height: u32,
        fps: u32,
    ) -> anyhow::Result<Self> {
        gst::init()?;

        // Per-connection input rate budget (events/sec + 1 s burst). High
        // enough to never throttle legitimate mouse motion, low enough to
        // stop a flood (S-M5).
        let input_rate = std::env::var("COORDINATOR_INPUT_RATE_LIMIT")
            .ok()
            .and_then(|v| v.trim().parse::<f64>().ok())
            .filter(|&r| r > 0.0)
            .unwrap_or(2000.0);

        Ok(Self {
            input_budget: Arc::new(Mutex::new(InputBudget::new(input_rate))),
            input_activity: Arc::new(AtomicI64::new(unix_secs_now())),
            fps_limit: Arc::new(AtomicU64::new(fps as u64)),
            timing: Default::default(),
            frames: Default::default(),
            routes: Default::default(),
            gesture: Default::default(),
            input_id: 0,
            clipboard: None,
            inputs: None,
            lifecycle: Default::default(),
            inner: Arc::new(Mutex::new(SessionInner {
                phase: Phase::Created,
                xdg_runtime_dir,
                render_node,
                width,
                height,
                compositor_width: width,
                compositor_height: height,
                fps,
                webrtc_bitrate_kbps: 0,
                webrtc_audio: None,
                webrtc_stun_server: String::new(),
                webrtc_turn_server: String::new(),
                compositor: None,
                webrtc: None,
                bridge_stop: Arc::new(AtomicBool::new(false)),
                resize_in_progress: false,
                pending_target: None,
                signaling_tx: None,
                pipeline_error_tx: None,
                compositor_watch_stop: Arc::new(AtomicBool::new(false)),
                video_preference: VideoPreference::H264,
                gcc: false,
                busy: false,
                motion: false,
                prefer_lan: false,
                last_keyframe: None,
                packet_size: 1200,
                audio_channels: 2,
                virtual_pad: Vec::new(),
                gamepads: Vec::new(),
                gamepad_deadzone: DEFAULT_GAMEPAD_DEADZONE,
            })),
        })
    }

    // ── Compositor ──────────────────────────────────────────────────────

    pub fn render_node(&self) -> String {
        self.inner.lock().render_node.clone()
    }

    /// Start the waylanddisplaysrc compositor pipeline.
    /// Returns the WAYLAND_DISPLAY socket name.
    pub fn start_compositor(&self, prefer_vulkan: bool) -> anyhow::Result<String> {
        let (xdg, render, w, h, fps) = {
            let inner = self.inner.lock();
            if inner.phase != Phase::Created {
                anyhow::bail!(
                    "start_compositor called from phase {:?}; expected Created",
                    inner.phase
                );
            }
            (
                inner.xdg_runtime_dir.clone(),
                inner.render_node.clone(),
                inner.compositor_width,
                inner.compositor_height,
                inner.fps,
            )
        };

        // Build the compositor without holding the lock — wayland startup
        // can take a few hundred ms and the lock is shared with signal
        // callbacks that fire on GStreamer's internal threads.
        let (compositor, display) = crate::pipeline::compositor::start(
            &xdg,
            &render,
            (w, h),
            fps,
            prefer_vulkan,
            &self.frames,
        )?;

        let mut inner = self.inner.lock();
        inner.compositor_watch_stop.store(false, Ordering::SeqCst);
        // Watch the compositor bus so a waylanddisplaysrc crash tears the
        // session down instead of silently freezing the stream (R-M4).
        let watch_bus = compositor.pipeline.bus();
        inner.compositor = Some(compositor);
        inner.phase = Phase::CompositorRunning;
        if let Some(bus) = watch_bus {
            crate::stream::webrtc::spawn_bus_watch(
                bus,
                Arc::clone(&inner.compositor_watch_stop),
                Arc::downgrade(&self.inner),
                "compositor",
            );
        }
        Ok(display)
    }

    /// Snapshot the sink's most recent frame without competing with the
    /// encoder callbacks. Never hold the game lock during scaling or JPEG work.
    pub fn latest_frame(&self) -> Option<gst::Sample> {
        let sink = self.inner.lock().compositor.as_ref()?.sink.clone()?;
        if self.frames.vulkan_capture() {
            return self.frames.snapshot();
        }
        sink.property::<Option<gst::Sample>>("last-sample")
    }

    pub fn compositor_size(&self) -> (u32, u32) {
        let inner = self.inner.lock();
        (inner.compositor_width, inner.compositor_height)
    }

    pub fn preview(&self, width: u32) -> Option<Vec<u8>> {
        frame_jpeg(&self.latest_frame()?, Some(width))
    }

    pub fn snapshot_jpeg(&self) -> Option<Vec<u8>> {
        frame_jpeg(&self.latest_frame()?, None)
    }

    // ── WebRTC ──────────────────────────────────────────────────────────

    /// One encoder and signalling state per client, one workload and input sink.
    pub fn peer(&self, bounds: Option<(u32, u32)>) -> anyhow::Result<Self> {
        let root = self.inner.lock();
        anyhow::ensure!(root.phase == Phase::CompositorRunning, "session closed");
        let (w, h) = fit_output(root.width, root.height, bounds);
        let mut peer = Self::new(
            root.xdg_runtime_dir.clone(),
            root.render_node.clone(),
            w,
            h,
            root.fps,
        )?;
        peer.frames = self.frames.clone();
        peer.input_activity = self.input_activity.clone();
        peer.routes = self.routes.clone();
        peer.inputs = Some(self.inner.clone());
        peer.configure_media(root.packet_size, root.audio_channels);
        peer.inner.lock().phase = Phase::CompositorRunning;
        Ok(peer)
    }

    /// Start WebRTC pipeline with encoding + bridging.
    /// The `signaling_tx` channel is used to send SDP offers and ICE candidates
    /// to the async WebSocket handler.
    pub fn start_webrtc(
        &self,
        bitrate_kbps: u32,
        audio: Option<pulse::Endpoint>,
        stun_server: &str,
        turn_server: &str,
        signaling_tx: mpsc::UnboundedSender<SignalingMessage>,
    ) -> anyhow::Result<()> {
        let mut inner = self.inner.lock();
        if inner.phase != Phase::CompositorRunning {
            anyhow::bail!(
                "start_webrtc called from phase {:?}; expected CompositorRunning",
                inner.phase
            );
        }
        inner.signaling_tx = Some(signaling_tx.clone());

        // Store config for pipeline restart on resize
        inner.webrtc_bitrate_kbps = bitrate_kbps;
        inner.webrtc_audio = audio;
        inner.webrtc_stun_server = stun_server.to_string();
        inner.webrtc_turn_server = turn_server.to_string();

        let Plan {
            encoder_name,
            codec,
            size,
            fragment,
            tunable,
            direct,
        } = Plan::new(
            &self.frames,
            inner.video_preference,
            (inner.width, inner.height),
            inner.fps,
            bitrate_kbps,
            inner.busy,
        );
        let gcc = inner.gcc
            && tunable
            && ["rtpgccbwe", "rtphdrexttwcc"]
                .iter()
                .all(|n| gst::ElementFactory::find(n).is_some());

        let (parse_pay, rtp_caps) = video::packetizer(codec);
        let rtp_caps = if gcc {
            format!("{rtp_caps},extmap-3=(string)http://www.ietf.org/id/draft-holmer-rmcat-transport-wide-cc-extensions-01,rtcp-fb-transport-cc=(boolean)true")
        } else {
            rtp_caps.to_string()
        };

        let audio_source = if inner.webrtc_audio.is_some() {
            "pulsesrc name=audio"
        } else {
            "audiotestsrc wave=silence is-live=true"
        };

        let mtu = inner.packet_size;
        let channels = inner.audio_channels;
        let opus = if channels == 2 { "OPUS" } else { "MULTIOPUS" };
        let audio_bitrate = channels * 64000;
        let parse_pay = format!("{parse_pay} mtu={mtu}");
        let pipeline_str = format!(
            "appsrc name=wolf_wl_src is-live=true do-timestamp=true \
               format=time max-buffers=1 block=false leaky-type=downstream \
             ! queue max-size-buffers=1 max-size-bytes=0 max-size-time=0 leaky=downstream \
             ! {fragment}\
             {parse_pay} \
             ! {rtp_caps} \
             ! webrtcbin name=webrtc bundle-policy=max-bundle \
             {audio_source} \
             ! queue max-size-buffers=10 leaky=downstream \
             ! audioconvert ! audioresample \
             ! audio/x-raw,rate=48000,channels={channels},format=S16LE \
             ! opusenc bitrate={audio_bitrate} frame-size=10 \
             ! rtpopuspay pt=97 \
             ! queue max-size-buffers=10 leaky=downstream \
             ! application/x-rtp,media=audio,encoding-name={opus},payload=97 \
             ! webrtc."
        );

        log::info!("WebRTC pipeline: {}", pipeline_str);

        let pipeline = gst::parse::launch(&pipeline_str)?;
        let pipeline = pipeline
            .downcast::<gst::Pipeline>()
            .map_err(|_| anyhow::anyhow!("Not a Pipeline"))?;

        if let Some(endpoint) = &inner.webrtc_audio {
            endpoint.bind(&pipeline)?;
        }

        let webrtcbin = pipeline
            .by_name("webrtc")
            .ok_or_else(|| anyhow::anyhow!("webrtcbin not found in pipeline"))?;

        if gcc {
            crate::stream::webrtc::enable_gcc(&webrtcbin, bitrate_kbps, signaling_tx);
        }

        // Video is linked first by parse_launch. Offer retransmissions before
        // negotiation so the receiver can request missing RTP packets.
        if let Some(video) = webrtcbin.static_pad("sink_0") {
            if let Some(t) =
                video.property::<Option<gst_webrtc::WebRTCRTPTransceiver>>("transceiver")
            {
                if t.find_property("do-nack").is_some() {
                    t.set_property("do-nack", true);
                }
            }
        }

        // Configure ICE servers
        crate::stream::webrtc::configure_ice(
            &webrtcbin,
            &inner.webrtc_stun_server,
            &inner.webrtc_turn_server,
            inner.prefer_lan,
        );

        // Setup signal handlers (negotiation, ICE, state changes, bus)
        crate::stream::webrtc::setup_signals(&webrtcbin, &pipeline, &self.inner);

        // Pad probes to measure framerate at various pipeline stages
        let encoder = video::encoder_element(&pipeline, &encoder_name);
        *self.timing.lock() = Default::default();
        if let Some(encoder) = encoder {
            crate::pipeline::timing::Timing::watch_encoder(&self.timing, &encoder);
        }

        let src = pipeline
            .by_name("wolf_wl_src")
            .ok_or_else(|| anyhow::anyhow!("missing encoder source"))?
            .downcast::<gst_app::AppSrc>()
            .map_err(|_| anyhow::anyhow!("expected appsrc"))?;
        self.frames.bind(&pipeline, &src, direct.is_some())?;
        // Pace this peer before scaling and encoding. Never slow the shared compositor.
        let limit = self.fps_limit.clone();
        let clock = Instant::now();
        let timing = self.timing.clone();
        let cadence = Mutex::new(FrameCadence::default());
        let source_fps = inner.fps as u64;
        if let Some(pad) = src.static_pad("src") {
            pad.add_probe(gst::PadProbeType::BUFFER, move |_, info| {
                let fps = limit.load(Ordering::Relaxed).max(1);
                if cadence
                    .lock()
                    .accept(clock.elapsed().as_nanos() as u64, fps, source_fps)
                {
                    if let Some(buffer) = info.buffer() {
                        timing.lock().capture(buffer);
                    }
                    gst::PadProbeReturn::Ok
                } else {
                    gst::PadProbeReturn::Drop
                }
            });
        }
        inner.bridge_stop = Arc::new(AtomicBool::new(false));

        // Set pipeline to PLAYING — ensures webrtcbin starts ICE/DTLS.
        // On failure, check the bus for the actual element error.
        if pipeline.set_state(gst::State::Playing).is_err() {
            let mut detail = String::from("unknown element");
            if let Some(bus) = pipeline.bus() {
                // Drain pending error messages to find out which element failed
                while let Some(msg) = bus.pop_filtered(&[gst::MessageType::Error]) {
                    if let gst::MessageView::Error(e) = msg.view() {
                        let src_name = msg.src().map(|s| s.name().to_string()).unwrap_or_default();
                        detail = format!("{}: {}", src_name, e.error());
                        log::error!("Pipeline element failed: {} — {}", src_name, e.error());
                        if let Some(dbg) = e.debug() {
                            log::error!("  debug: {}", dbg);
                        }
                    }
                }
            }
            let _ = pipeline.set_state(gst::State::Null);
            anyhow::bail!("Pipeline failed to go PLAYING ({})", detail);
        }

        // Create data channel for input events
        crate::stream::webrtc::setup_data_channel(
            &webrtcbin,
            self.receiver(),
            inner.motion,
            self.clipboard.clone(),
        );
        let subscription = self.frames.attach(src, direct);

        // Actively poll the WebRTC pipeline bus for fatal errors (R-M3).
        // bridge_stop doubles as the watch's stop flag: stop_webrtc sets it
        // before tearing the pipeline down, so the watch exits cleanly.
        if let Some(bus) = pipeline.bus() {
            crate::stream::webrtc::spawn_bus_watch(
                bus,
                Arc::clone(&inner.bridge_stop),
                Arc::downgrade(&self.inner),
                "webrtc",
            );
        }

        inner.webrtc = Some(Webrtc {
            output_size: size,
            rtt: Default::default(),
            pipeline,
            webrtcbin,
            subscription,
        });
        inner.phase = Phase::Streaming;

        log::info!("WebRTC pipeline started");
        Ok(())
    }

    // ── Signaling helpers ───────────────────────────────────────────────

    /// Set remote SDP answer from the browser.
    pub fn set_remote_answer(&self, sdp_text: &str) -> anyhow::Result<()> {
        let inner = self.inner.lock();
        let webrtc = inner
            .webrtc
            .as_ref()
            .ok_or_else(|| anyhow::anyhow!("WebRTC not started"))?;

        let sdp = gst_sdp::SDPMessage::parse_buffer(sdp_text.as_bytes())
            .map_err(|e| anyhow::anyhow!("Failed to parse SDP answer: {e}"))?;

        if let Some(encoder) = webrtc.pipeline.by_name("streamarr_nvenc") {
            if !webrtc::has_picture_feedback(&sdp) {
                log::info!("No PLI/FIR negotiated, using periodic recovery frames");
                encoder.set_property("gop-size", inner.fps.max(1) as i32);
            }
        }
        log::info!(
            "TWCC answer: {}",
            sdp_text.contains("transport-wide-cc") && sdp_text.contains(" transport-cc")
        );
        let answer =
            gst_webrtc::WebRTCSessionDescription::new(gst_webrtc::WebRTCSDPType::Answer, sdp);

        let promise = gst::Promise::new();
        webrtc
            .webrtcbin
            .emit_by_name::<()>("set-remote-description", &[&answer, &promise]);
        promise.interrupt();

        log::info!(
            "Remote SDP answer set, RTX: {}, NACK: {}",
            sdp_text.to_ascii_lowercase().contains(" rtx/90000"),
            sdp_text
                .lines()
                .any(|l| l.starts_with("a=rtcp-fb:") && l.ends_with(" nack"))
        );
        Ok(())
    }

    /// Add ICE candidate from the browser.
    pub fn add_ice_candidate(&self, mline_index: u32, candidate: &str) -> anyhow::Result<()> {
        let inner = self.inner.lock();
        let webrtc = inner
            .webrtc
            .as_ref()
            .ok_or_else(|| anyhow::anyhow!("WebRTC not started"))?;

        log::debug!(
            "Adding remote ICE candidate (mline={}): {:.80}",
            mline_index,
            candidate
        );
        webrtc
            .webrtcbin
            .emit_by_name::<()>("add-ice-candidate", &[&mline_index, &candidate.to_string()]);
        Ok(())
    }

    /// Send a JSON input event to the compositor, honouring the per-peer
    /// input rate budget. Over-budget events are dropped (S-M5). Activity is
    /// recorded so the idle reaper sees data-channel/WS input (R-H1).
    pub fn send_input(&self, json_str: &str) {
        self.receiver()(json_str);
    }

    fn receiver(&self) -> impl Fn(&str) + Send + Sync + 'static {
        self.input_receiver(self.input_id, self.input_budget.clone())
    }

    /// Input only. No WebRTC peer, frame capture, sound, keyboard or clipboard.
    pub fn phone_input(&self, id: u64, player: usize) -> impl Fn(&str) + Send + Sync + 'static {
        self.routes.lock().enter_phone(id, player);
        self.input_receiver(id, Arc::new(Mutex::new(InputBudget::new(480.0))))
    }

    fn input_receiver(
        &self,
        id: u64,
        budget: Arc<Mutex<InputBudget>>,
    ) -> impl Fn(&str) + Send + Sync + 'static {
        let routes = self.routes.clone();
        let root = self.inputs.as_ref().unwrap_or(&self.inner).clone();
        let activity = self.input_activity.clone();
        move |text| {
            if text.len() > 2048 {
                return;
            }
            let Ok(event) = serde_json::from_str(text) else {
                return;
            };
            if !budget.lock().allow() {
                return;
            }
            routes.lock().route(id, &event, |v| {
                activity.store(unix_secs_now(), Ordering::Relaxed);
                dispatch(&root, v);
            })
        }
    }

    pub fn register_guest(&mut self, id: u64, player: Option<usize>) {
        self.input_id = id;
        self.clipboard = None;
        if let Some(player) = player {
            self.assign_guest(id, player);
        }
    }

    pub fn assign_guest(&self, id: u64, player: usize) {
        let root = self.inputs.as_ref().unwrap_or(&self.inner);
        self.routes
            .lock()
            .enter_guest(id, player, |v| dispatch(root, v));
    }

    pub fn guest_pad(&self, id: u64) -> Option<usize> {
        self.routes.lock().guest_pad(id)
    }

    pub fn controller_lent(&self) -> bool {
        self.routes.lock().lent()
    }

    pub fn party_active(&self) -> bool {
        self.routes.lock().party_active()
    }

    pub fn set_party(&self, enabled: bool) {
        self.routes.lock().set_party(enabled)
    }

    pub fn revoke_guest(&self, id: u64) {
        self.routes.lock().leave(id, |v| dispatch(&self.inner, v));
    }

    pub fn register_inputs(&mut self, id: u64, pending: bool, session_id: &str) {
        let routes = self.routes.clone();
        let root = self.inputs.as_ref().unwrap_or(&self.inner).clone();
        let dir = std::path::Path::new(&root.lock().xdg_runtime_dir)
            .join("sessions")
            .join(session_id);
        let budget = self.input_budget.clone();
        let activity = self.input_activity.clone();
        self.clipboard = Some(Arc::new(crate::input::clipboard::Clipboard::new(
            dir,
            move |code| {
                let routes = routes.lock();
                if !routes.active(id) || !budget.lock().allow() {
                    return false;
                }
                activity.store(unix_secs_now(), Ordering::Relaxed);
                if let Some(code) = code {
                    routes.chord(code, |event| dispatch(&root, event));
                }
                true
            },
        )));
        self.input_id = id;
        self.routes.lock().enter(id, pending)
    }
    pub fn take_inputs(&self) {
        if let Some(root) = &self.inputs {
            self.routes
                .lock()
                .takeover(self.input_id, |v| dispatch(root, v))
        }
    }
    pub fn release_inputs(&self) {
        if let Some(root) = &self.inputs {
            self.routes
                .lock()
                .leave(self.input_id, |v| dispatch(root, v))
        }
    }

    pub fn configure_media(&self, packet_size: u32, channels: u32) {
        let mut inner = self.inner.lock();
        inner.packet_size = packet_size;
        inner.audio_channels = channels;
    }
    pub fn set_video_preference(
        &self,
        preference: VideoPreference,
        gcc: bool,
        busy: bool,
        motion: bool,
        prefer_lan: bool,
    ) {
        let mut inner = self.inner.lock();
        inner.video_preference = preference;
        inner.gcc = gcc;
        inner.busy = busy;
        inner.motion = motion;
        inner.prefer_lan = prefer_lan;
    }

    pub fn pad_count(&self) -> usize {
        let inner = self.inner.lock();
        inner.virtual_pad.len().max(inner.gamepads.len()).min(4)
    }

    pub fn feedback(&self, player: Option<usize>) -> Vec<String> {
        self.inner
            .lock()
            .virtual_pad
            .iter_mut()
            .enumerate()
            .filter(|(i, _)| player.is_none_or(|pad| *i == pad))
            .filter_map(|(i, p)| p.feedback(if player.is_some() { 0 } else { i }))
            .collect()
    }

    pub fn set_pad(&self, pad: crate::input::virtual_pad::Pad) {
        self.inner.lock().virtual_pad.push(pad);
    }

    /// Enable browser-gamepad input for this session.
    ///
    /// `container_name` is the session container's Docker name. Docker's
    /// embedded DNS resolves it from inside the shared session network, so
    /// the packets find the container without pinning an IP that could
    /// change on restart.
    ///
    pub fn configure_gamepad(&self, remote: Option<&str>, deadzone: f64, controllers: u32) {
        let mut inner = self.inner.lock();
        inner.gamepad_deadzone = if deadzone.is_finite() {
            deadzone.clamp(0.0, 0.95)
        } else {
            DEFAULT_GAMEPAD_DEADZONE
        };
        let Some(container_name) = remote else {
            return;
        };
        inner.gamepads = (0..controllers.clamp(1, 4) as u8)
            .map(|player| crate::input::gamepad::RemoteGamepad::new(container_name, player))
            .collect();
        log::info!(
            "Gamepad enabled for session (target {}:{}, deadzone {:.2})",
            container_name,
            crate::input::gamepad::DEFAULT_REMOTE_GAMEPAD_PORT,
            inner.gamepad_deadzone,
        );
    }

    /// Release every held button and recentre the sticks.
    ///
    /// Called when the client goes away so a disconnect cannot leave a game
    /// holding a direction. Safe to call on a session without a gamepad.
    pub fn release_gamepad(&self) {
        let mut inner = self.inner.lock();
        for pad in &mut inner.virtual_pad {
            pad.release();
        }
        for gp in &mut inner.gamepads {
            gp.release_all();
        }
    }

    /// Whether a WebRTC stream is currently live. Used to reject a second
    /// WebSocket to an already-streaming session (R-M1).
    pub fn is_streaming(&self) -> bool {
        self.inner.lock().phase == Phase::Streaming
    }

    /// Seconds elapsed since the last input event over any transport.
    /// Used by the idle reaper (R-H1).
    pub fn seconds_since_input(&self) -> i64 {
        let last = self.input_activity.load(Ordering::Relaxed);
        (unix_secs_now() - last).max(0)
    }

    /// Install the watch sender the pipeline bus-watch threads use to
    /// signal fatal errors to the async WS handler (R-M3/R-M4/R-M6).
    pub fn set_error_sender(&self, tx: tokio::sync::watch::Sender<bool>) {
        self.inner.lock().pipeline_error_tx = Some(tx);
    }

    // Only renegotiate raw caps on this subscriber. Keep the shared display intact.
    pub fn scale_encoder(&self, percent: u32) {
        let (filter, (w, h)) = {
            let inner = self.inner.lock();
            let Some(peer) = inner.webrtc.as_ref() else {
                return;
            };
            let Some(filter) = peer.pipeline.by_name("streamarr_size") else {
                return;
            };
            (filter, peer.output_size)
        };
        let mut caps = filter.property::<gst::Caps>("caps");
        let Some(s) = caps.make_mut().structure_mut(0) else {
            return;
        };
        let dimension = |n: u32| (((n * percent + 100) / 200).max(1) * 2) as i32;
        let (width, height) = (dimension(w), dimension(h));
        if s.get::<i32>("width").ok() == Some(width) && s.get::<i32>("height").ok() == Some(height)
        {
            return;
        }
        s.set("width", width);
        s.set("height", height);
        log::info!("Encoder output {width}x{height} ({percent}%)");
        filter.set_property("caps", &caps);
    }

    pub fn timing_report(&self) -> String {
        // Never hold the session lock while emitting signals into GStreamer.
        let peer = self.inner.try_lock().and_then(|inner| {
            inner
                .webrtc
                .as_ref()
                .map(|w| (w.webrtcbin.clone(), w.rtt.clone()))
        });
        let rtt_ms = peer.and_then(|(bin, rtt)| rtt.poll(&bin));
        self.timing.lock().report(rtt_ms)
    }

    pub fn tune_peer(&self, bitrate: u32, fps: u32) {
        let mut inner = self.inner.lock();
        self.fps_limit
            .store(fps.min(inner.fps) as u64, Ordering::Relaxed);
        if inner.webrtc_bitrate_kbps != bitrate {
            if let Some(encoder) = inner
                .webrtc
                .as_ref()
                .and_then(|w| video::tunable_encoder(&w.pipeline))
            {
                // NVENC can tune bitrate in place. Changing VBV as well
                // tears down the encoder and forces a blurry intra frame.
                encoder.set_property("bitrate", bitrate);
                inner.webrtc_bitrate_kbps = bitrate;
            }
        }
    }

    /// Request an IDR keyframe from the encoder.
    pub fn request_keyframe(&self) {
        let mut inner = self.inner.lock();
        if inner
            .last_keyframe
            .is_some_and(|t| t.elapsed().as_millis() < 500)
        {
            return;
        }
        inner.last_keyframe = Some(Instant::now());
        let pipeline = inner.webrtc.as_ref().map(|w| w.pipeline.clone());
        drop(inner);
        if let Some(pipeline) = pipeline {
            webrtc::force_keyframe(&pipeline);
        }
    }

    // ── WebRTC teardown (for resize) ───────────────────────────────────

    /// Stop the bridge thread and WebRTC pipeline, but keep the compositor
    /// running and preserve the signaling channel.  Used by
    /// `change_resolution` to rebuild the encoder pipeline at the new size.
    fn stop_webrtc(&self) {
        // Take ownership of resources under a brief lock — the actual
        // GStreamer teardown must NOT hold `inner`, because webrtcbin signal
        // callbacks (`on-ice-candidate`, data-channel `on-message-string`)
        // try to acquire the same lock from the pipeline's internal threads.
        // Holding it across `pipeline.set_state(Null)` deadlocks when an
        // active ICE/TURN connection emits a final event during teardown.
        let webrtc = {
            let mut inner = self.inner.lock();
            inner.bridge_stop.store(true, Ordering::SeqCst);
            inner.webrtc.take()
        };

        if let Some(webrtc) = webrtc {
            drop(webrtc.subscription);
            if !crate::stream::webrtc::close_relays(&webrtc.webrtcbin) {
                crate::server::metrics::ICE_CLOSE_FAILURES_TOTAL.inc();
                log::warn!("ICE agent unavailable or TURN release timed out");
            }
            let _ = webrtc.pipeline.set_state(gst::State::Null);
            let _ = webrtc.pipeline.state(gst::ClockTime::from_seconds(3));
        }
        let mut inner = self.inner.lock();
        // Drop back to CompositorRunning when we tore down a live stream;
        // if we were already stopped (full teardown path) keep that state.
        if inner.phase == Phase::Streaming {
            inner.phase = Phase::CompositorRunning;
        }
    }

    /// Stop only the WebRTC pipeline and bridge thread while keeping the
    /// compositor and application container alive for reconnect grace.
    pub fn stop_webrtc_pipeline(&self) {
        let _guard = self.lifecycle.lock();
        self.stop_webrtc();
        self.inner.lock().signaling_tx = None;
    }

    // ── Resolution change (pipeline restart) ────────────────────────────

    /// Change the compositor resolution by tearing down the WebRTC
    /// pipeline, updating the capsfilter while no downstream consumer
    /// exists, and rebuilding a fresh encoder pipeline at the new size.
    ///
    /// This avoids the `gst_video_frame_copy` assertion that occurs when
    /// VA-API hardware encoders receive buffers at a different resolution
    /// than their internal state during a live caps renegotiation.
    pub fn change_resolution(&self, width: u32, height: u32) -> anyhow::Result<()> {
        let Some(_guard) = self.lifecycle.try_lock() else {
            return Ok(());
        };
        if !self.is_streaming() {
            return Ok(());
        }
        // Round to even numbers — H.264/H.265 encoders require even dimensions
        let width = (width + 1) & !1;
        let height = (height + 1) & !1;

        if width < 64 || height < 64 || width > 7680 || height > 4320 {
            anyhow::bail!(
                "Resolution {}x{} out of range (64–7680 × 64–4320)",
                width,
                height
            );
        }

        // ── Coalesce rapid resize requests ──
        // Record the latest target. If another invocation is already running
        // the rebuild, hand off to it (it will observe our pending_target
        // when it finishes its current iteration). Otherwise become the
        // owner of the rebuild loop. This collapses a flurry of fullscreen
        // animation events into at most one extra rebuild instead of N.
        {
            let mut inner = self.inner.lock();
            inner.pending_target = Some((width, height));
            if inner.resize_in_progress {
                return Ok(());
            }
            inner.resize_in_progress = true;
        }

        // Ensure the in-progress flag is always cleared on exit, even on
        // early return from the `?` operator inside the loop.
        struct InProgressGuard<'a>(&'a Mutex<SessionInner>);
        impl Drop for InProgressGuard<'_> {
            fn drop(&mut self) {
                let mut inner = self.0.lock();
                inner.resize_in_progress = false;
                inner.pending_target = None;
            }
        }
        let _guard = InProgressGuard(&self.inner);

        loop {
            // Pick up the latest target the user has asked for.
            let (target_w, target_h, old_w, old_h, bitrate, audio, signaling_tx) = {
                let inner = self.inner.lock();
                let (tw, th) = match inner.pending_target {
                    Some(t) => t,
                    None => return Ok(()),
                };

                // Nothing to do — already at the target size.
                if tw == inner.width && th == inner.height {
                    return Ok(());
                }

                // Dead zone: skip changes ≤ 8 px in both axes.
                let dw = (tw as i64 - inner.width as i64).unsigned_abs();
                let dh = (th as i64 - inner.height as i64).unsigned_abs();
                if dw <= 8 && dh <= 8 {
                    log::debug!(
                            "Resolution change {}x{} → {}x{} suppressed (Δ{}×Δ{} within 8 px dead zone)",
                            inner.width, inner.height, tw, th, dw, dh
                        );
                    return Ok(());
                }

                let signaling_tx =
                    inner.signaling_tx.as_ref().cloned().ok_or_else(|| {
                        anyhow::anyhow!("No signaling channel for WebRTC restart")
                    })?;

                (
                    tw,
                    th,
                    inner.width,
                    inner.height,
                    inner.webrtc_bitrate_kbps,
                    inner.webrtc_audio.clone(),
                    signaling_tx,
                )
            };

            log::info!(
                "Stream resolution change {}x{} → {}x{}: rebuilding encoder pipeline",
                old_w,
                old_h,
                target_w,
                target_h
            );

            // ── Stop WebRTC pipeline + bridge ──
            self.stop_webrtc();

            // Update only the *stream* resolution. The wayland compositor
            // keeps producing at its original size; videoscale in the new
            // pipeline bridges between the two. Live wayland resolution
            // changes stall the game (~45 s) on every resize and result
            // in the picture reverting to the original size anyway.
            {
                let mut inner = self.inner.lock();
                inner.width = target_w;
                inner.height = target_h;
            }

            // ── Rebuild WebRTC pipeline at the new resolution ──
            let (stun_server, turn_server) = {
                let inner = self.inner.lock();
                (
                    inner.webrtc_stun_server.clone(),
                    inner.webrtc_turn_server.clone(),
                )
            };
            if let Err(e) =
                self.start_webrtc(bitrate, audio, &stun_server, &turn_server, signaling_tx)
            {
                // Rebuilding at the new size failed — rather than leave the
                // client staring at a frozen/black frame with no encoder,
                // signal the async handler to tear the session down (R-M6).
                log::error!("Resize rebuild failed ({e}); signalling session teardown");
                if let Some(tx) = self.inner.lock().pipeline_error_tx.as_ref() {
                    let _ = tx.send(true);
                }
                return Err(e);
            }

            log::info!(
                "Resolution change complete: {}x{} → {}x{} — WebRTC pipeline restarted",
                old_w,
                old_h,
                target_w,
                target_h
            );

            // If the user requested a different size while we were rebuilding,
            // loop and apply it. Otherwise we're done.
            {
                let mut inner = self.inner.lock();
                match inner.pending_target {
                    Some((pw, ph)) if pw == target_w && ph == target_h => {
                        inner.pending_target = None;
                        return Ok(());
                    }
                    None => return Ok(()),
                    _ => {} // new target arrived — continue the loop
                }
            }
        }
    }

    /// Stop all pipelines and release resources.
    pub fn stop(&self) {
        // Stop WebRTC pipeline + bridge thread (reuses stop_webrtc logic)
        self.stop_webrtc();

        let mut inner = self.inner.lock();

        inner.virtual_pad.clear();
        // Stop the compositor bus-watch thread before tearing the pipeline
        // down so it doesn't misread the shutdown EOS as a fatal error.
        inner.compositor_watch_stop.store(true, Ordering::SeqCst);

        // Stop compositor pipeline. Taking ownership drops the contained
        // element/capsfilter/sink with the struct.
        if let Some(compositor) = inner.compositor.take() {
            let _ = compositor.pipeline.set_state(gst::State::Null);
            log::info!("Compositor pipeline stopped");
        }

        // Clean up sockets
        crate::pipeline::compositor::cleanup_stale_sockets(&inner.xdg_runtime_dir);

        // Clear channel
        inner.signaling_tx = None;
        inner.phase = Phase::Stopped;
    }

    /// Returns the current lifecycle phase. Useful for tests and metrics.
    #[cfg(test)]
    pub fn phase(&self) -> Phase {
        self.inner.lock().phase
    }
}

/// Select the nearest source frame on an absolute timeline. Rebasing on each
/// late arrival loses frames at non-integral ratios such as 120 -> 90 Hz.
#[derive(Default)]
struct FrameCadence {
    rate: u64,
    next_ns: u64,
}

impl FrameCadence {
    fn accept(&mut self, now: u64, rate: u64, source: u64) -> bool {
        if rate >= source {
            self.rate = 0;
            return true;
        }
        let period = 1_000_000_000 / rate;
        let tolerance = 500_000_000 / source;
        if self.rate != rate || now.saturating_sub(self.next_ns) >= period {
            self.rate = rate;
            self.next_ns = now + period;
            return true;
        }
        if now + tolerance < self.next_ns {
            return false;
        }
        self.next_ns += period;
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fractional_cadence_resists_timer_jitter_and_resets_after_stalls() {
        for rate in [24, 30, 45, 60, 90, 120] {
            let mut cadence = FrameCadence::default();
            let delivered = (0..1200u64)
                .filter(|i| {
                    let now = i * 1_000_000_000 / 120 + (i % 5) * 90_000;
                    cadence.accept(now, rate, 120)
                })
                .count();
            assert_eq!(delivered as u64, 10 * rate);
            assert!(cadence.accept(12_000_000_000, 60, 120));
            assert!(!cadence.accept(12_001_000_000, 60, 120));
            assert!(cadence.accept(12_002_000_000, 90, 120));
        }
    }

    fn new_session() -> StreamSession {
        StreamSession::new(
            "/tmp/coordinator-test".to_string(),
            "/dev/null".to_string(),
            1920,
            1080,
            60,
        )
        .expect("new session")
    }

    #[test]
    fn four_players_send_to_distinct_retropad_ports_and_revoke_independently() {
        use crate::input::gamepad::{encode_joypad, RemoteGamepad, RetroPadButton};
        use std::{net::UdpSocket, time::Duration};

        let session = new_session();
        session.inner.lock().phase = Phase::CompositorRunning;
        session.set_party(true);
        let mut receivers = Vec::new();
        let mut peers = Vec::new();
        for player in 0..4 {
            let receiver = UdpSocket::bind("127.0.0.1:0").unwrap();
            receiver
                .set_read_timeout(Some(Duration::from_secs(1)))
                .unwrap();
            session
                .inner
                .lock()
                .gamepads
                .push(RemoteGamepad::for_receiver(&receiver));
            receivers.push(receiver);
            let mut peer = session.peer(None).unwrap();
            if player == 0 {
                peer.register_inputs(1, false, "local-test");
            } else {
                peer.register_guest(1 + player as u64, Some(player));
                assert!(peer.clipboard.is_none());
            }
            peers.push(peer);
        }
        assert_eq!(session.pad_count(), 4);
        let receive = |n: usize, button: RetroPadButton, down: bool| {
            let mut packet = [0; 20];
            assert_eq!(receivers[n].recv(&mut packet).unwrap(), packet.len());
            assert_eq!(packet, encode_joypad(0, button as i32, down));
        };
        // One guest has exhausted its burst. Other peers retain separate budgets.
        peers[3].input_budget.lock().input_rate = 0.0;
        peers[3].send_input(r#"{"type":"gamepadbutton","index":3,"pressed":true}"#);
        peers[3].input_budget.lock().input_rate = 100.0;
        peers[3].input_budget.lock().input_tokens = 100.0;
        for (n, peer) in peers.iter().enumerate() {
            peer.send_input(r#"{"type":"gamepadbutton","player":0,"index":0,"pressed":true}"#);
            receive(n, RetroPadButton::A, true);
        }
        session.revoke_guest(2);
        receive(1, RetroPadButton::A, false);
        peers[1].send_input(r#"{"type":"gamepadbutton","player":2,"index":1,"pressed":true}"#);
        peers[2].send_input(r#"{"type":"gamepadtrigger","index":1,"value":240}"#);
        receive(2, RetroPadButton::R2, true);
        peers[2].send_input(r#"{"type":"gamepadtrigger","index":1,"value":0}"#);
        receive(2, RetroPadButton::R2, false);
        for n in [0, 2, 3] {
            peers[n].release_inputs();
            receive(n, RetroPadButton::A, false);
        }
        for receiver in receivers {
            receiver.set_nonblocking(true).unwrap();
            assert_eq!(
                receiver.recv(&mut [0; 20]).unwrap_err().kind(),
                std::io::ErrorKind::WouldBlock
            );
        }
    }

    #[test]
    fn new_session_starts_in_created_phase() {
        let session = new_session();
        assert_eq!(session.phase(), Phase::Created);
    }

    #[test]
    fn start_webrtc_rejects_before_compositor() {
        let session = new_session();
        let (tx, _rx) = mpsc::unbounded_channel();
        let err = session
            .start_webrtc(5000, None, "", "", tx)
            .expect_err("phase guard rejects");
        assert!(
            err.to_string().contains("expected CompositorRunning"),
            "{err}"
        );
    }

    #[test]
    fn stop_transitions_to_stopped() {
        let session = new_session();
        session.stop();
        assert_eq!(session.phase(), Phase::Stopped);
    }

    #[test]
    fn start_compositor_rejects_when_already_stopped() {
        let session = new_session();
        session.stop();
        let err = session
            .start_compositor(false)
            .expect_err("phase guard rejects after stop");
        assert!(err.to_string().contains("expected Created"), "{err}");
    }
}

fn frame_jpeg(sample: &gst::Sample, preview_width: Option<u32>) -> Option<Vec<u8>> {
    let info = gstreamer_video::VideoInfo::from_caps(sample.caps()?).ok()?;
    // convert_sample expects system-memory caps. Map the buffer only for a requested JPEG.
    let mapped;
    let sample = if sample.caps()?.features(0)?.contains("memory:CUDAMemory") {
        let caps = info.to_caps().ok()?;
        mapped = gst::Sample::builder()
            .buffer(&sample.buffer_owned()?)
            .caps(&caps)
            .build();
        &mapped
    } else {
        sample
    };
    let (width, height, limit, timeout) = if let Some(width) = preview_width {
        let (w, h) = preview::dimensions((info.width(), info.height()), width);
        (
            w as i32,
            h as i32,
            if width > 640 {
                3 * 1024 * 1024
            } else {
                256 * 1024
            },
            1,
        )
    } else {
        // Use the source caps before any per-peer codec or resolution limit.
        (
            info.width() as i32,
            info.height() as i32,
            12 * 1024 * 1024,
            3,
        )
    };
    let caps = gst::Caps::builder("image/jpeg")
        .field("width", width)
        .field("height", height)
        .field("pixel-aspect-ratio", gst::Fraction::new(1, 1))
        .build();
    let jpeg =
        gstreamer_video::convert_sample(sample, &caps, gst::ClockTime::from_seconds(timeout))
            .ok()?;
    let bytes = jpeg.buffer()?.map_readable().ok()?;
    (bytes.len() <= limit).then(|| bytes.to_vec())
}

#[test]
fn notification_preview_encodes_raw_frame() {
    gst::init().unwrap();
    check_preview_format(gstreamer_video::VideoFormat::Bgra);
}

#[test]
fn notification_preview_encodes_nv12_frame() {
    gst::init().unwrap();
    check_preview_format(gstreamer_video::VideoFormat::Nv12);
}

#[cfg(test)]
fn check_preview_format(format: gstreamer_video::VideoFormat) {
    let info = gstreamer_video::VideoInfo::builder(format, 5120, 1440)
        .build()
        .unwrap();
    let sample = gst::Sample::builder()
        .caps(&info.to_caps().unwrap())
        .buffer(&gst::Buffer::from_slice(vec![64u8; info.size()]))
        .build();
    for (limit, width, height) in [
        (Some(384), 384, 108),
        (Some(1280), 1280, 360),
        (Some(1920), 1920, 540),
        (Some(2560), 2560, 720),
        (None, 5120, 1440),
        (Some(640), 640, 180),
    ] {
        let bytes = frame_jpeg(&sample, limit).unwrap();
        assert!(bytes.starts_with(&[0xff, 0xd8]));
        // JPEG start of frame contains the big-endian height followed by width.
        let sof = bytes
            .windows(9)
            .find(|b| b.starts_with(&[0xff, 0xc0]))
            .unwrap();
        assert_eq!(u16::from_be_bytes([sof[5], sof[6]]), height);
        assert_eq!(u16::from_be_bytes([sof[7], sof[8]]), width);
    }
}
