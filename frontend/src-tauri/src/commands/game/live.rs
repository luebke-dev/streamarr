use super::*;

use gstreamer as gst;
use gstreamer::prelude::*;
use gstreamer_webrtc as gst_webrtc;

// The pipeline's *decisions* live in the core; these are the types they are
// expressed in. Imported here rather than at the top of the file so that a
// build without `gamestream` does not mention them at all.
use streamarr_desktop_player::game_pipeline::{
    attach_decode_branch, make_webrtcbin_with_ice, DecodePlan, DisplayServer, IceConfig, Platform,
    VideoCodec,
};

mod metrics;
mod signaling;

use metrics::{DisplayMeter, Network, ReceiverMetrics};
#[cfg(test)]
pub(crate) use signaling::offer_candidates;
use signaling::{answer_offer, apply_message, default_route, signaling_loop};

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
    let body =
        |joined| serde_json::from_str::<serde_json::Value>(&renewal_body("live", joined)).unwrap();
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
                "AV1 ist mit diesem Decoder nicht verfügbar. Bitte HEVC oder Auto wählen.".into(),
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

        let (channel_tx, channel_rx) = std::sync::mpsc::channel::<gst_webrtc::WebRTCDataChannel>();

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
                    network.lock().unwrap().reset_sequence();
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
        let fast_send = |data: &str| fast.is_some_and(|c| c.send_string_full(Some(data)).is_ok());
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
                    pip.set_alpha_mod((screen.layout.opacity.clamp(0., 1.) * 255.).round() as u8);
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
                GameCommand::PhysicalKey(message) | GameCommand::Input(message) => send(message),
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
