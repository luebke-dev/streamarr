//! WebRTC helper functions and GStreamer signal handlers.
//!
//! [`configure_ice`] and [`redact_turn_url`] are pure helpers; the
//! `setup_*` functions register closures on a `webrtcbin` element that
//! read [`SessionInner`] through an `Arc<Mutex<_>>`. Those signal
//! callbacks fire on GStreamer's internal threads, so they take the lock
//! briefly and never block on async work.

use crate::stream::{SessionInner, SignalingMessage};

use glib::prelude::*;
use gstreamer as gst;
use gstreamer::prelude::*;
use gstreamer_webrtc as gst_webrtc;

use parking_lot::Mutex;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

/// Drop the TURN allocations before GStreamer stops the ICE thread. Setting
/// the pipeline to NULL alone leaves relays reserved after a peer disappears.
/// Called on a blocking worker, outside SessionInner and peer locks.
pub fn close_relays(webrtcbin: &gst::Element) -> bool {
    use std::ffi::c_void;
    use std::time::{Duration, Instant};

    // GStreamer 1.26 exposes the underlying NiceAgent but has no close action.
    // libnice >= 0.1.16 provides the asynchronous release operation.
    #[link(name = "nice")]
    extern "C" {
        fn nice_agent_close_async(
            agent: *mut c_void,
            callback: extern "C" fn(*mut c_void, *mut c_void, *mut c_void),
            data: *mut c_void,
        );
    }
    extern "C" fn complete(_: *mut c_void, _: *mut c_void, data: *mut c_void) {
        // SAFETY: libnice calls this once, consuming its reference even if
        // the worker already stopped waiting for an unreachable relay.
        let done = unsafe { Arc::<AtomicBool>::from_raw(data.cast()) };
        done.store(true, Ordering::Release);
    }
    let Some(ice) = webrtcbin.property::<Option<glib::Object>>("ice-agent") else {
        return false;
    };
    if ice.find_property("agent").is_none() {
        return false;
    }
    let Some(agent) = ice.property::<Option<glib::Object>>("agent") else {
        return false;
    };
    if agent.type_().name() != "NiceAgent" {
        return false;
    }
    let context = glib::MainContext::new();
    let done = Arc::new(AtomicBool::new(false));
    let _ = context.with_thread_default(|| {
        // SAFETY: the checked NiceAgent stays alive through the call and
        // GAsyncReadyCallback receives one owned reference to the flag.
        unsafe {
            nice_agent_close_async(
                agent.as_ptr().cast(),
                complete,
                Arc::into_raw(done.clone()).cast_mut().cast(),
            )
        }
        let start = Instant::now();
        while !done.load(Ordering::Acquire) && start.elapsed() < Duration::from_millis(500) {
            if !context.iteration(false) {
                std::thread::sleep(Duration::from_millis(2))
            }
        }
    });
    done.load(Ordering::Acquire)
}

/// Configure STUN and TURN servers on the webrtcbin element. TURN URLs
/// contain credentials in the userinfo portion, so the log line uses
/// [`redact_turn_url`] to avoid leaking them.
// Docker bridge only. Publish this same UDP range 1:1 on the LAN address.
// Keep all ICE candidates, including STUN and TURN, for other networks.
static LAN_MIN: std::sync::OnceLock<u32> = std::sync::OnceLock::new();

pub fn configure_lan_ports() -> anyhow::Result<()> {
    let port = std::env::var("COORDINATOR_LAN_MIN_PORT")
        .unwrap_or_else(|_| "48100".into())
        .parse::<u32>()?;
    anyhow::ensure!(
        (1024..=65520).contains(&port),
        "Invalid COORDINATOR_LAN_MIN_PORT"
    );
    let _ = LAN_MIN.set(port);
    Ok(())
}

fn lan_ports() -> std::ops::RangeInclusive<u32> {
    let min = LAN_MIN.get().copied().unwrap_or(48100);
    min..=min + 15
}

fn lan_address() -> Option<std::net::Ipv4Addr> {
    std::env::var("COORDINATOR_LAN_IP")
        .ok()?
        .parse::<std::net::Ipv4Addr>()
        .ok()
        .filter(|ip| ip.is_private())
}

fn lan_candidate(candidate: &str, lan: std::net::Ipv4Addr) -> Option<String> {
    let mut parts: Vec<_> = candidate.split_ascii_whitespace().collect();
    if parts.len() < 8
        || !parts[2].eq_ignore_ascii_case("udp")
        || parts[6..8] != ["typ", "host"]
        || !lan_ports().contains(&parts[5].parse::<u32>().ok()?)
    {
        return None;
    }
    let ip = parts[4].parse::<std::net::Ipv4Addr>().ok()?;
    if ip == lan || !ip.is_private() {
        return None;
    }
    let host = lan.to_string();
    parts[4] = &host;
    Some(parts.join(" "))
}

#[test]
fn maps_only_published_udp_host_candidates() {
    let ip = "192.168.1.5".parse().unwrap();
    let host = "candidate:1 1 UDP 1234 172.20.0.2 48103 typ host generation 0";
    assert_eq!(
        lan_candidate(host, ip),
        Some(host.replace("172.20.0.2", "192.168.1.5"))
    );
    for s in [
        host.replace("host", "relay"),
        host.replace("UDP", "tcp"),
        host.replace("48103", "48116"),
        host.replace("172.20.0.2", "::1"),
    ] {
        assert!(lan_candidate(&s, ip).is_none());
    }
}

// A published host path should not wait seconds for STUN gathering.
// Keep the normal retry count and all relay candidates. Link and retry
// connections use libnice defaults.
fn tune_lan_gathering(ice: &glib::Object) {
    if ice.find_property("agent").is_none() {
        return;
    }
    if let Some(agent) = ice.property::<Option<glib::Object>>("agent") {
        if agent.type_().name() == "NiceAgent"
            && agent.find_property("stun-initial-timeout").is_some()
        {
            agent.set_property("stun-initial-timeout", 60u32);
        }
    }
}

pub fn configure_ice(
    webrtcbin: &gst::Element,
    stun_server: &str,
    turn_server: &str,
    prefer_lan: bool,
) {
    if lan_address().is_some() {
        if let Some(ice) = webrtcbin.property::<Option<glib::Object>>("ice-agent") {
            if ice.find_property("min-rtp-port").is_some()
                && ice.find_property("max-rtp-port").is_some()
            {
                ice.set_property("max-rtp-port", *lan_ports().end());
                ice.set_property("min-rtp-port", *lan_ports().start());
                if prefer_lan {
                    tune_lan_gathering(&ice);
                }
            }
        }
    }
    if !stun_server.is_empty() {
        webrtcbin.set_property_from_str("stun-server", stun_server);
        log::info!("STUN server: {}", stun_server);
    }
    if !turn_server.is_empty() {
        webrtcbin.set_property_from_str("turn-server", turn_server);
        log::info!("TURN server: {}", redact_turn_url(turn_server));
    }
}

/// Replace the userinfo (`user:pass@`) part of a TURN URL with
/// `<redacted>` so the credentials don't end up in plaintext logs.
pub fn redact_turn_url(url: &str) -> String {
    if let Some((scheme, rest)) = url.split_once("://") {
        if let Some((_creds, host)) = rest.split_once('@') {
            return format!("{scheme}://<redacted>@{host}");
        }
    }
    url.to_string()
}

/// Trigger SDP offer generation on the given webrtcbin and forward the
/// resulting offer to the WebSocket handler through `signaling_tx`. The
/// callback runs on GStreamer's promise thread; it takes the lock just
/// long enough to read the channel sender.
pub fn create_offer(webrtcbin: &gst::Element, inner_arc: &Arc<Mutex<SessionInner>>) {
    let webrtcbin_clone = webrtcbin.clone();
    let inner_arc_clone = Arc::clone(inner_arc);

    let promise = gst::Promise::with_change_func(move |reply| match reply {
        Ok(Some(reply)) => {
            let offer = match reply.get::<gst_webrtc::WebRTCSessionDescription>("offer") {
                Ok(offer) => offer,
                Err(e) => {
                    log::error!("Failed to get offer from reply: {}", e);
                    return;
                }
            };

            // Set local description
            let promise_local = gst::Promise::new();
            webrtcbin_clone.emit_by_name::<()>("set-local-description", &[&offer, &promise_local]);
            promise_local.interrupt();

            // Get SDP text
            let sdp_text = match offer.sdp().as_text() {
                Ok(text) => text,
                Err(e) => {
                    log::error!("Failed to get SDP text: {}", e);
                    return;
                }
            };

            log::info!("SDP offer created ({} bytes)", sdp_text.len());

            let inner = inner_arc_clone.lock();
            if let Some(tx) = &inner.signaling_tx {
                let _ = tx.send(SignalingMessage::SdpOffer(sdp_text));
            }
        }
        Ok(None) => {
            log::error!("SDP offer promise returned empty reply");
        }
        Err(e) => {
            log::error!("SDP offer promise error: {:?}", e);
        }
    });

    webrtcbin.emit_by_name::<()>("create-offer", &[&None::<gst::Structure>, &promise]);
}

/// Send a complete upstream event directly to the video encoder. The
/// WebRTC bin also has audio and data branches which cannot handle it.
pub(super) fn force_keyframe(pipeline: &gst::Pipeline) {
    let encoder = crate::pipeline::video::tunable_encoder(pipeline);
    let target = encoder.as_ref().unwrap_or_else(|| pipeline.upcast_ref());
    if !target.send_event(gstreamer_video::UpstreamForceKeyUnitEvent::builder().build()) {
        log::warn!("Could not request a recovery frame");
    }
}

/// Clients without picture loss feedback still need periodic recovery.
/// Payload 96 is the primary video stream for every supported codec.
pub(super) fn has_picture_feedback(sdp: &gstreamer_sdp::SDPMessageRef) -> bool {
    sdp.medias()
        .filter(|m| m.media() == Some("video"))
        .filter_map(|m| m.caps_from_media(96))
        .any(|caps| {
            caps.iter()
                .any(|s| s.has_field("rtcp-fb-nack-pli") || s.has_field("rtcp-fb-ccm-fir"))
        })
}

/// Register all WebRTC signal handlers: negotiation, ICE candidates,
/// connection state, and bus message watch.
pub fn setup_signals(
    webrtcbin: &gst::Element,
    pipeline: &gst::Pipeline,
    inner_arc: &Arc<Mutex<SessionInner>>,
) {
    // on-negotiation-needed → create offer
    {
        log::info!("Registering on-negotiation-needed signal handler");
        let webrtcbin_weak = webrtcbin.downgrade();
        let inner_clone = Arc::clone(inner_arc);
        webrtcbin.connect("on-negotiation-needed", false, move |_values| {
            log::info!("WebRTC negotiation needed — creating offer");
            if let Some(webrtcbin) = webrtcbin_weak.upgrade() {
                create_offer(&webrtcbin, &inner_clone);
            }
            None
        });
    }

    // on-ice-candidate → forward via channel
    {
        let inner_clone = Arc::clone(inner_arc);
        webrtcbin.connect("on-ice-candidate", false, move |values| {
            let mline_index: u32 = match values.get(1).and_then(|v| v.get().ok()) {
                Some(v) => v,
                None => {
                    log::warn!("on-ice-candidate signal missing mline index — skipping");
                    return None;
                }
            };
            let candidate: String = match values.get(2).and_then(|v| v.get().ok()) {
                Some(v) => v,
                None => {
                    log::warn!("on-ice-candidate signal missing candidate string — skipping");
                    return None;
                }
            };
            log::debug!("ICE candidate (mline={}): {:.80}", mline_index, candidate);

            let inner = inner_clone.lock();
            if let Some(tx) = &inner.signaling_tx {
                if let Some(mapped) = lan_address().and_then(|lan| lan_candidate(&candidate, lan)) {
                    let _ = tx.send(SignalingMessage::IceCandidate {
                        mline_index,
                        candidate: mapped,
                    });
                }
                let _ = tx.send(SignalingMessage::IceCandidate {
                    mline_index,
                    candidate,
                });
            }
            None
        });
    }

    webrtcbin.connect_notify(Some("ice-connection-state"), |webrtcbin, _| {
        let state: gst_webrtc::WebRTCICEConnectionState =
            webrtcbin.property("ice-connection-state");
        log::info!("ICE connection state: {:?}", state);
    });

    // ICE may connect before DTLS is ready to deliver the first frame.
    // A reconnected receiver also needs a fresh reference picture.
    let pipeline_weak = pipeline.downgrade();
    webrtcbin.connect_notify(Some("connection-state"), move |webrtcbin, _| {
        let state: gst_webrtc::WebRTCPeerConnectionState = webrtcbin.property("connection-state");
        log::info!("WebRTC connection state: {:?}", state);
        if state == gst_webrtc::WebRTCPeerConnectionState::Connected {
            if let Some(pipeline) = pipeline_weak.upgrade() {
                pipeline.call_async(force_keyframe);
            }
        }
    });

    // NOTE: bus observation is handled by an actively-polled watch thread
    // (see `spawn_bus_watch`), NOT `bus.add_signal_watch()` — Coordinator has
    // no GLib main loop, so signal-watch callbacks would never fire.
}

/// Spawn a dedicated OS thread that polls `bus` for ERROR/EOS/WARNING.
///
/// Coordinator runs no GLib main loop, so `bus.add_signal_watch()` callbacks
/// never dispatch. This thread uses the blocking `timed_pop_filtered` API
/// instead. On a fatal ERROR or EOS it signals the async WS handler via the
/// session's `pipeline_error_tx` so the session is torn down instead of
/// silently freezing (R-M3/R-M4). The thread exits when `stop` is set (the
/// pipeline is being torn down) or the bus is dropped.
pub fn spawn_bus_watch(
    bus: gst::Bus,
    stop: Arc<AtomicBool>,
    inner_weak: std::sync::Weak<Mutex<SessionInner>>,
    label: &'static str,
) {
    let _ = std::thread::Builder::new()
        .name(format!("bus-watch-{label}"))
        .spawn(move || {
            while !stop.load(Ordering::Relaxed) {
                let msg = bus.timed_pop_filtered(
                    gst::ClockTime::from_mseconds(200),
                    &[
                        gst::MessageType::Error,
                        gst::MessageType::Eos,
                        gst::MessageType::Warning,
                    ],
                );
                let Some(msg) = msg else { continue };
                // Closing ICE can notify SCTP while this thread is blocked
                // in timed_pop_filtered. That is expected during teardown.
                if stop.load(Ordering::Acquire) {
                    break;
                }
                match msg.view() {
                    gst::MessageView::Warning(w) => {
                        log::warn!(
                            "{label} pipeline WARNING: {}\n{}",
                            w.error(),
                            w.debug().unwrap_or_default()
                        );
                    }
                    gst::MessageView::Error(e) => {
                        log::error!(
                            "{label} pipeline ERROR: {}\n{}",
                            e.error(),
                            e.debug().unwrap_or_default()
                        );
                        if !stop.load(Ordering::Relaxed) {
                            if let Some(inner) = inner_weak.upgrade() {
                                if let Some(tx) = inner.lock().pipeline_error_tx.as_ref() {
                                    let _ = tx.send(true);
                                }
                            }
                        }
                        break;
                    }
                    gst::MessageView::Eos(_) => {
                        log::info!("{label} pipeline EOS");
                        if !stop.load(Ordering::Relaxed) {
                            if let Some(inner) = inner_weak.upgrade() {
                                if let Some(tx) = inner.lock().pipeline_error_tx.as_ref() {
                                    let _ = tx.send(true);
                                }
                            }
                        }
                        break;
                    }
                    _ => {}
                }
            }
            log::debug!("{label} bus-watch thread exiting");
        });
}

/// Create the WebRTC data channel for input events with fallback.
///
/// The data channel is the primary input transport (low latency, no
/// signaling round-trip). The WebSocket path is still available as a
/// fallback in case the browser-side `RTCDataChannel.send` fails.
pub fn setup_data_channel(
    webrtcbin: &gst::Element,
    receive: impl Fn(&str) + Send + Sync + 'static,
    motion: bool,
    clipboard: Option<Arc<crate::input::clipboard::Clipboard>>,
) {
    let receive = Arc::new(receive);
    for label in ["input", "motion"] {
        if label == "motion" && !motion {
            continue;
        }
        let receive = receive.clone();
        let options =
            gst::Structure::builder("application/x-datachannel").field("ordered", label == "input");
        let options = if label == "motion" {
            options.field("max-retransmits", 0i32)
        } else {
            options
        }
        .build();

        let channel_result: Result<glib::Object, _> =
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                webrtcbin.emit_by_name::<glib::Object>("create-data-channel", &[&label, &options])
            }));

        match channel_result {
            Ok(channel) => {
                channel.connect("on-open", false, move |_| {
                    log::info!("WebRTC data channel '{label}' opened");
                    None
                });

                let clipboard = clipboard.clone().filter(|_| label == "input");
                channel.connect("on-message-string", false, move |values| {
                    if let Ok(message) = values[1].get::<String>() {
                        // The WebSocket fallback uses the same peer input routing.
                        if let Some(body) = message.strip_prefix("clip1:") {
                            if let (Some(clip), Ok(peer)) =
                                (&clipboard, values[0].get::<gst_webrtc::WebRTCDataChannel>())
                            {
                                clip.handle(&peer, body);
                            }
                        } else {
                            receive(&message);
                        }
                    }
                    None
                });

                log::info!("WebRTC data channel '{label}' created");
            }
            Err(_) => {
                log::warn!("Data channel {label} unavailable");
            }
        }
    }
}

// BUNDLE uses one sender. Feed estimates back to the existing per-peer
// quality controller so the user cap and manual mode remain authoritative.
pub fn enable_gcc(
    bin: &gst::Element,
    kbps: u32,
    tx: tokio::sync::mpsc::UnboundedSender<SignalingMessage>,
) {
    bin.connect("request-aux-sender", false, move |_| {
        let Ok(gcc) = gst::ElementFactory::make("rtpgccbwe")
            .property("max-bitrate", 160_000_000u32)
            // Static menus can look like a slow path. Keep a conservative
            // pacing window for the next burst. Actual encoder rate can
            // still fall below it on loss, jitter or delayed packets.
            .property("min-bitrate", kbps.clamp(1000, 15000) * 1000)
            .property("estimated-bitrate", kbps.clamp(1000, 150000) * 1000)
            .build()
        else {
            return Some(None::<gst::Element>.to_value());
        };
        let last = std::sync::Mutex::new(None::<std::time::Instant>);
        let sender = tx.clone();
        gcc.connect_notify(Some("estimated-bitrate"), move |obj, _| {
            let Ok(mut last) = last.try_lock() else {
                return;
            };
            if last.is_some_and(|t| t.elapsed().as_millis() < 250) {
                return;
            }
            *last = Some(std::time::Instant::now());
            let _ = sender.send(SignalingMessage::Bandwidth(
                obj.property::<u32>("estimated-bitrate") / 1000,
            ));
        });
        Some(gcc.to_value())
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn recovery_needs_feedback_for_the_video_payload() {
        gst::init().unwrap();
        for (feedback, expected) in [
            ("a=rtcp-fb:96 nack pli", true),
            ("a=rtcp-fb:* ccm fir", true),
            ("a=rtcp-fb:96 nack", false),
            ("a=rtcp-fb:97 nack pli", false),
            ("a=rtcp-fb:96 transport-cc", false),
        ] {
            let answer = format!(
                "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=rtpmap:96 H264/90000\r\n{feedback}\r\n\
                 m=audio 9 UDP/TLS/RTP/SAVPF 97\r\na=rtpmap:97 OPUS/48000/2\r\na=rtcp-fb:* nack pli\r\n"
            );
            let sdp = gstreamer_sdp::SDPMessage::parse_buffer(answer.as_bytes()).unwrap();
            assert_eq!(has_picture_feedback(&sdp), expected, "{feedback}");
        }
    }

    #[test]
    fn recovery_targets_the_encoder_with_an_immediate_header_request() {
        gst::init().unwrap();
        let pipeline =
            gst::parse::launch("fakesrc num-buffers=1 ! identity name=streamarr_nvenc ! fakesink")
                .unwrap()
                .downcast::<gst::Pipeline>()
                .unwrap();
        let encoder = pipeline.by_name("streamarr_nvenc").unwrap();
        let pad = encoder.static_pad("src").unwrap();
        let (tx, rx) = std::sync::mpsc::channel();
        pad.add_probe(gst::PadProbeType::EVENT_UPSTREAM, move |_, info| {
            if let Some(event) = info.event() {
                if let Ok(request) = gstreamer_video::UpstreamForceKeyUnitEvent::parse(event) {
                    tx.send(request).unwrap();
                    return gst::PadProbeReturn::Handled;
                }
            }
            gst::PadProbeReturn::Ok
        });
        pipeline.set_state(gst::State::Paused).unwrap();
        force_keyframe(&pipeline);
        pipeline.set_state(gst::State::Null).unwrap();
        let request = rx.try_recv().unwrap();
        assert!(request.all_headers);
        assert!(request.running_time.is_none());
    }

    #[test]
    fn lan_gathering_only_shortens_the_initial_timeout() {
        gst::init().unwrap();
        let peer = gst::ElementFactory::make("webrtcbin").build().unwrap();
        let ice = peer.property::<glib::Object>("ice-agent");
        let agent = ice.property::<glib::Object>("agent");
        let retries = agent.property::<u32>("stun-max-retransmissions");
        tune_lan_gathering(&ice);
        assert_eq!(agent.property::<u32>("stun-initial-timeout"), 60);
        assert_eq!(agent.property::<u32>("stun-max-retransmissions"), retries);
    }

    #[test]
    fn releases_an_ice_agent_even_before_the_first_frame() {
        gst::init().unwrap();
        let peer = gst::ElementFactory::make("webrtcbin").build().unwrap();
        assert!(close_relays(&peer));
    }

    #[test]
    fn redact_strips_credentials() {
        assert_eq!(
            redact_turn_url("turn://user:pass@host:3478"),
            "turn://<redacted>@host:3478"
        );
    }

    #[test]
    fn redact_passes_through_creds_free_urls() {
        assert_eq!(redact_turn_url("turn://host:3478"), "turn://host:3478");
        assert_eq!(redact_turn_url("turns://host:5349"), "turns://host:5349");
    }

    #[test]
    fn redact_handles_urls_without_scheme() {
        // Streamarr sometimes stores the bare host:port; the helper should
        // not crash and should leave it untouched.
        assert_eq!(redact_turn_url("host:3478"), "host:3478");
    }
}
