//! An independent, bounded subscriber to the game's compositor and Pulse sink.
//! No player UI, microphone, companion media or WebRTC packets enter the mux.
use crate::{pipeline::bridge::Frames, server::auth, server::state::AppState};
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    Json,
};
use gst::prelude::*;
use gstreamer as gst;
use std::{
    sync::{Arc, OnceLock},
    time::{Duration, Instant},
};
use tokio::sync::watch;

#[derive(serde::Deserialize)]
pub struct Command {
    action: Action,
    #[serde(default)]
    key: String,
}

#[derive(serde::Deserialize)]
#[serde(rename_all = "lowercase")]
enum Action {
    Start,
    BandwidthTest,
    Relay,
    Stop,
    Status,
}

pub struct Broadcast {
    started: Arc<OnceLock<Instant>>,
    stop: watch::Sender<bool>,
    status: watch::Receiver<&'static str>,
}

impl Drop for Broadcast {
    fn drop(&mut self) {
        self.stop.send_replace(true);
    }
}

fn valid_key(key: &str) -> bool {
    key.starts_with("live_")
        && (16..=256).contains(&key.len())
        && key
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
}

pub async fn control(
    State(state): State<Arc<AppState>>,
    Path(id): Path<String>,
    headers: HeaderMap,
    Json(cmd): Json<Command>,
) -> Result<Json<serde_json::Value>, StatusCode> {
    let principal = auth::verify_bearer(
        &headers,
        &state.config.jwt_secret,
        &state.config.jwt_audience,
    )
    .map_err(|_| StatusCode::UNAUTHORIZED)?;
    if state.config.jwt_secret.is_empty() || !principal.has_scope(&format!("lightrays:twitch:{id}"))
    {
        return Err(StatusCode::FORBIDDEN);
    }
    // Serialize starts for an account, including simultaneous clicks on different devices.
    let _guard = state.twitch_control.lock().await;
    let owned: Vec<_> = state
        .sessions
        .lock()
        .await
        .iter()
        .filter(|(_, s)| s.owner_sub == principal.subject)
        .map(|(i, s)| (i.clone(), s.clone()))
        .collect();
    let session = &owned
        .iter()
        .find(|(i, _)| i == &id)
        .ok_or(StatusCode::NOT_FOUND)?
        .1;
    let mut slot = session.twitch.lock().await;
    match cmd.action {
        Action::Stop => {
            slot.take();
        }
        Action::Start | Action::BandwidthTest | Action::Relay => {
            let relay = matches!(cmd.action, Action::Relay);
            if !relay
                && std::env::var("CONTENTCREATORR_OWNER").ok().as_deref()
                    == Some(principal.subject.as_str())
            {
                return Err(StatusCode::FORBIDDEN);
            }
            let ingest = if relay {
                if std::env::var("CONTENTCREATORR_OWNER").ok().as_deref()
                    != Some(principal.subject.as_str())
                {
                    return Err(StatusCode::FORBIDDEN);
                }
                let base =
                    std::env::var("CONTENTCREATORR_INGEST").map_err(|_| StatusCode::CONFLICT)?;
                let secret = std::env::var("CONTENTCREATORR_INGEST_KEY")
                    .map_err(|_| StatusCode::CONFLICT)?;
                if !(base.starts_with("rtmp://") || base.starts_with("rtmps://"))
                    || secret.len() < 24
                    || !secret
                        .bytes()
                        .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
                {
                    return Err(StatusCode::CONFLICT);
                }
                Some((
                    format!("{}/placeholder", base.trim_end_matches('/')),
                    format!("streamarr?user=streamarr&pass={secret}"),
                ))
            } else {
                None
            };
            if !relay && !valid_key(&cmd.key) {
                return Err(StatusCode::BAD_REQUEST);
            }
            if session.peers.lock().await.len() == 0 {
                return Err(StatusCode::CONFLICT);
            }
            for (other, s) in &owned {
                if other != &id
                    && s.twitch.lock().await.as_ref().is_some_and(|b| {
                        *b.status.borrow() == "starting" || *b.status.borrow() == "live"
                    })
                {
                    return Err(StatusCode::CONFLICT);
                }
            }
            if slot
                .as_ref()
                .is_none_or(|b| matches!(*b.status.borrow(), "failed" | "off"))
            {
                let sink = session.audio_sink.clone().ok_or(StatusCode::CONFLICT)?;
                let frames = session.stream.frames.clone();
                let (stop, rx) = watch::channel(false);
                let (status, result) = watch::channel("starting");
                let started = Arc::new(OnceLock::new());
                let upload_start = started.clone();
                let weak = Arc::downgrade(session);
                let diagnostic = matches!(cmd.action, Action::BandwidthTest);
                // Only signed internal diagnostics may select Twitch Inspector.
                let key = if matches!(cmd.action, Action::BandwidthTest) {
                    format!("{}?bandwidthtest=true", cmd.key)
                } else {
                    cmd.key
                };
                tokio::task::spawn_blocking(move || {
                    let result = publish(
                        frames,
                        sink,
                        ingest.unwrap_or_else(|| {
                            ("rtmps://live.twitch.tv:443/app/placeholder".to_owned(), key)
                        }),
                        rx,
                        &status,
                        &upload_start,
                        || {
                            !diagnostic
                                || weak
                                    .upgrade()
                                    .is_some_and(|s| s.peers.blocking_lock().len() > 0)
                        },
                    );
                    if result.is_err() {
                        log::warn!("Twitch broadcast failed");
                    }
                    status.send_replace(if result.is_ok() { "off" } else { "failed" });
                });
                *slot = Some(Broadcast {
                    stop,
                    status: result,
                    started,
                });
            }
        }
        Action::Status => {}
    }
    let status = slot.as_ref().map_or("off", |b| *b.status.borrow());
    let mut result = serde_json::json!({"status":status});
    if status == "live" {
        if let Some(started) = slot.as_ref().and_then(|b| b.started.get()) {
            result["elapsed_seconds"] = started.elapsed().as_secs().into();
        }
    }
    Ok(Json(result))
}

pub(crate) fn graph(frames: &Frames, sink: &str) -> String {
    let gpu = frames.cuda_capture();
    let adapter = frames.adapter();
    let nv = adapter.available("nvh264enc")
        && (gpu || (adapter.available("cudaupload") && adapter.available("cudaconvertscale")));
    let convert = if nv {
        if gpu {
            "cudaconvertscale add-borders=true ! video/x-raw(memory:CUDAMemory),format=NV12"
        } else {
            "cudaupload ! cudaconvertscale add-borders=true ! video/x-raw(memory:CUDAMemory),format=NV12"
        }
    } else if gpu {
        "cudadownload ! video/x-raw ! videoconvertscale add-borders=true ! video/x-raw,format=I420"
    } else {
        "videoconvertscale add-borders=true ! video/x-raw,format=I420"
    };
    let encoder = if nv {
        "nvh264enc rc-mode=cbr bitrate=6000 gop-size=120 bframes=0 zerolatency=true"
    } else {
        "x264enc bitrate=6000 key-int-max=120 speed-preset=veryfast tune=zerolatency"
    };
    adapter.map_pipeline(format!("appsrc name=frames is-live=true do-timestamp=true format=time max-buffers=2 block=false leaky-type=downstream \
        ! videorate ! video/x-raw(ANY),framerate=60/1 ! {convert},width=1920,height=1080,pixel-aspect-ratio=1/1 \
        ! {encoder} ! h264parse config-interval=-1 ! video/x-h264,stream-format=avc,alignment=au ! queue ! mux.video \
        pulsesrc name=audio ! audioconvert ! audioresample ! audio/x-raw,channels=2,rate=48000 \
        ! voaacenc bitrate=160000 ! aacparse ! audio/mpeg,mpegversion=4,stream-format=raw ! queue ! mux.audio \
        flvmux name=mux streamable=true ! {sink}"))
}

fn publish(
    frames: Frames,
    sink: String,
    destination: (String, String),
    rx: watch::Receiver<bool>,
    status: &watch::Sender<&'static str>,
    started: &OnceLock<Instant>,
    connected: impl Fn() -> bool,
) -> anyhow::Result<()> {
    let pipeline = gst::parse::launch(&graph(
        &frames,
        "rtmp2sink name=out sync=false async=false timeout=10 location=rtmps://live.twitch.tv:443/app/placeholder",
    ))?
    .downcast::<gst::Pipeline>()
    .map_err(|_| anyhow::anyhow!("pipeline"))?;
    let get = |name| {
        pipeline
            .by_name(name)
            .ok_or_else(|| anyhow::anyhow!("missing element"))
    };
    let src = get("frames")?
        .downcast::<gstreamer_app::AppSrc>()
        .map_err(|_| anyhow::anyhow!("appsrc"))?;
    let audio = get("audio")?;
    audio.set_property("device", format!("{sink}.monitor"));
    if let Ok(server) = std::env::var("LIGHTRAYS_PULSE_SERVER") {
        if !server.is_empty() {
            audio.set_property("server", server);
        }
    }
    let out = get("out")?;
    // Never interpolate a credential into a pipeline, log message or process argument.
    out.set_property("location", destination.0);
    out.set_property("stream", destination.1);
    let bus = pipeline.bus().ok_or_else(|| anyhow::anyhow!("bus"))?;
    if *rx.borrow() {
        return Ok(());
    }
    frames.bind(&pipeline, &src, false)?;
    let sub = frames.attach(src, None);
    let run = || -> anyhow::Result<()> {
        pipeline.set_state(gst::State::Playing)?;
        let mut bytes = 0;
        let mut last = Instant::now();
        let mut peer = Instant::now();
        while !*rx.borrow() {
            if let Some(message) = bus.timed_pop_filtered(
                gst::ClockTime::from_mseconds(250),
                &[gst::MessageType::Error, gst::MessageType::Eos],
            ) {
                // Raw RTMP errors can include the stream key. Log only local element
                // names and the GLib error domain, never message or debug text.
                if let gst::MessageView::Error(err) = message.view() {
                    let source = err.src().map(|s| s.name()).unwrap_or_default();
                    let error = err.error();
                    let reason = match (error.message(), err.debug()) {
                        (_, Some(d)) if d.contains("not-negotiated") => "caps negotiation",
                        (m, _) if m.contains("publish") => "publish rejected or disconnected",
                        (m, _) if m.contains("connect") => "connection",
                        (m, _) if m.contains("TLS") => "TLS",
                        _ => "other",
                    };
                    log::warn!(
                        "Twitch pipeline error at {} ({}): {reason}",
                        source,
                        err.error().domain().as_str()
                    );
                } else {
                    log::warn!("Twitch pipeline ended unexpectedly");
                }
                anyhow::bail!("publish failed");
            }
            if connected() {
                peer = Instant::now();
            } else if peer.elapsed() >= Duration::from_secs(15) {
                break;
            }
            let sent = out
                .property::<gst::Structure>("stats")
                .get::<u64>("out-bytes-total")
                .unwrap_or(0);
            if sent > bytes && sent > 16384 {
                bytes = sent;
                last = Instant::now();
                status.send_if_modified(|s| {
                    if *s == "live" {
                        false
                    } else {
                        let _ = started.set(last);
                        *s = "live";
                        true
                    }
                });
            }
            if last.elapsed() > Duration::from_secs(20) {
                log::warn!("Twitch upload stalled after {bytes} bytes");
                anyhow::bail!("publish stalled");
            }
        }
        Ok(())
    };
    let result = run();
    drop(sub);
    let _ = pipeline.set_state(gst::State::Null);
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_twitch_keys() {
        assert!(valid_key("live_123456789_abcdef"));
        for k in [
            "",
            "live_123456789_ab?test=1",
            "live_12345678_abc/extra",
            "rtmp://other.invalid/app/key",
        ] {
            assert!(!valid_key(k));
        }
    }
    #[test]
    fn private_pipeline() {
        gst::init().unwrap();
        if [
            "voaacenc",
            "x264enc",
            "pulsesrc",
            "flvmux",
            "h264parse",
            "aacparse",
        ]
        .iter()
        .all(|n| gst::ElementFactory::find(n).is_some())
        {
            gst::parse::launch(&graph(&Frames::default(), "fakesink")).unwrap();
        }
    }
}
