//! WebRTC receiver construction shared by initial connection, reconnect and handoff.
use super::*;
use std::sync::{
    atomic::AtomicU64,
    mpsc::{Receiver, Sender},
};

pub(super) struct ReceiverConfig<'a> {
    pub ice: &'a IceConfig,
    pub options: &'a GameOptions,
    pub codec: &'a Arc<Mutex<Option<VideoCodec>>>,
    #[cfg(all(feature = "libmpv", target_os = "linux"))]
    pub allow_dma: &'a std::cell::Cell<bool>,
}

type Connected = (
    ReceiverPeer,
    Receiver<gstreamer_app::AppSink>,
    Receiver<gst_webrtc::WebRTCDataChannel>,
    Receiver<gst::Element>,
);

fn attach_audio(
    pipeline: &gst::Pipeline,
    pad: &gst::Pad,
    volume_tx: &Sender<gst::Element>,
) -> Result<(), Box<dyn std::error::Error>> {
    let branch = gst::parse::bin_from_description(
                "queue max-size-time=60000000 leaky=downstream ! rtpopusdepay ! opusdec ! audioconvert ! audioresample ! volume name=streamarr_audio volume=0 ! autoaudiosink sync=false", true)?;
    if let Some(volume) = branch.by_name("streamarr_audio") {
        let _ = volume_tx.send(volume);
    }
    pipeline.add(&branch)?;
    pad.link(&branch.static_pad("sink").ok_or("Tonanschluss fehlt")?)?;
    branch.sync_state_with_parent()?;
    log::info!("Opus-Audio verbunden");

    Ok(())
}

fn video_plan(
    codec: VideoCodec,
    plan_platform: Platform,
    plan_display: DisplayServer,
    full_chroma: bool,
    decoder: &str,
) -> DecodePlan {
    let decoder = if full_chroma { "software" } else { decoder };
    let mut plan = DecodePlan::new(codec, plan_platform, plan_display, false);
    plan.full_chroma = full_chroma;
    match decoder {
        "software" => plan.decoder_candidates = vec![codec.software_decoder()],
        "hardware" => plan
            .decoder_candidates
            .retain(|d| *d != codec.software_decoder()),
        _ => {}
    }
    // webrtcbin already reorders RTP using its own jitter buffer.
    plan.stages.remove(0);
    plan.decoder_index -= 1;
    plan.stages.last_mut().unwrap().factory = "appsink".into();

    plan
}

pub(super) fn connect(
    config: &ReceiverConfig<'_>,
    outbound_tx: &tokio::sync::mpsc::UnboundedSender<String>,
    frames: &Arc<AtomicU64>,
    network: &Arc<Mutex<Network>>,
) -> Result<Connected, Box<dyn std::error::Error>> {
    let ice = config.ice;
    let options = config.options;
    let full_chroma = options.codec == "hevc444";
    let codec_shared = config.codec;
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
    let webrtc = make_webrtcbin_with_ice("recvonly", ice)?;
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
        let decoder = options.decoder.clone();
        #[cfg(all(feature = "libmpv", target_os = "linux"))]
        let allow_dma = config.allow_dma.get();
        let codec_stat = codec_shared.clone();
        webrtc.connect_pad_added(move |_webrtc, pad| {
            if pad.direction() != gst::PadDirection::Src {
                return;
            }
            let Some(caps) = pad.current_caps() else {
                return;
            };
            let Some(structure) = caps.structure(0) else {
                return;
            };
            let Some(pipeline) = pipeline_weak.upgrade() else {
                return;
            };
            let link = || -> Result<(), Box<dyn std::error::Error>> {
                if structure.get::<String>("media").ok().as_deref() == Some("audio") {
                    return attach_audio(&pipeline, pad, &volume_tx);
                }
                let encoding = structure.get::<String>("encoding-name")?;
                let codec = VideoCodec::from_encoding_name(&encoding).ok_or("Unbekannter Codec")?;
                let plan = video_plan(codec, plan_platform, plan_display, full_chroma, &decoder);
                let monitor = measure.clone();
                pad.add_probe(gst::PadProbeType::BUFFER, move |_, info| {
                    if let Some(buffer) = info.buffer() {
                        if let Ok(data) = buffer.map_readable() {
                            if data.len() >= 12 {
                                monitor.lock().unwrap().record(
                                    u16::from_be_bytes([data[2], data[3]]),
                                    data.len() as u64,
                                );
                            }
                        }
                    }
                    gst::PadProbeReturn::Ok
                });
                let first = attach_decode_branch(&pipeline, &plan, frames_for_pad.clone())?;
                let video = pipeline
                    .by_name("streamarr-game-video")
                    .ok_or("Videosenke fehlt")?
                    .downcast::<gstreamer_app::AppSink>()
                    .map_err(|_| "Videosenke ungültig")?;
                *codec_stat.lock().unwrap() = Some(codec);
                #[cfg(all(feature = "libmpv", target_os = "linux"))]
                if allow_dma
                    && pipeline
                        .by_name("streamarr-game-decoder")
                        .and_then(|d| d.factory())
                        .is_some_and(|f| {
                            matches!(f.name().as_str(), "vah265dec" | "vah264dec" | "vaav1dec")
                        })
                {
                    crate::commands::game_dma::negotiate(&video);
                }
                if let Some(decoder) = pipeline.by_name("streamarr-game-decoder") {
                    for name in ["sink", "src"] {
                        let Some(pad) = decoder.static_pad(name) else {
                            continue;
                        };
                        let metrics = decoder_metrics.clone();
                        pad.add_probe(gst::PadProbeType::BUFFER, move |_, info| {
                            if let Some(pts) = info.buffer().and_then(|b| b.pts()) {
                                metrics.lock().unwrap().frame(
                                    name == "sink",
                                    pts,
                                    std::time::Instant::now(),
                                );
                            }
                            gst::PadProbeReturn::Ok
                        });
                    }
                }
                sink_tx.send(video)?;
                pad.link(&first.static_pad("sink").ok_or("Videoanschluss fehlt")?)?;
                Ok(())
            };
            if let Err(e) = link() {
                log::error!("WebRTC-Empfang: {e}");
            }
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
}

#[test]
fn webrtc_plan_respects_decoder_and_uses_one_jitter_buffer() {
    for codec in [VideoCodec::H264, VideoCodec::H265, VideoCodec::Av1] {
        let plan = video_plan(
            codec,
            Platform::Linux,
            DisplayServer::None,
            false,
            "hardware",
        );
        assert!(!plan.decoder_candidates.contains(&codec.software_decoder()));
        assert_eq!(plan.stages.last().unwrap().factory, "appsink");
        assert!(!plan
            .stages
            .iter()
            .any(|stage| stage.factory == "rtpjitterbuffer"));
    }
    let plan = video_plan(
        VideoCodec::H265,
        Platform::Linux,
        DisplayServer::Wayland,
        true,
        "hardware",
    );
    assert_eq!(
        plan.decoder_candidates,
        vec![VideoCodec::H265.software_decoder()]
    );
    assert!(plan.full_chroma);
}
