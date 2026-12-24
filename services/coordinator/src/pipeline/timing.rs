//! One window per receiver. Samples contain only timestamps, never pixel data.
use gst::prelude::*;
use gstreamer as gst;
use gstreamer_webrtc::WebRTCStatsType;
use parking_lot::Mutex;
use std::collections::VecDeque;
use std::sync::Arc;
use std::time::{Duration, Instant};

// RTCP reports arrive every few seconds. get-stats returns the previous
// report again between updates, even if the client stopped responding.
#[derive(PartialEq)]
struct RttSample {
    ms: f64,
    ssrc: Option<u32>,
    sequence: Option<u32>,
}

fn remote_rtt(stats: &gst::StructureRef) -> Option<RttSample> {
    // Audio and video share a single ICE transport (max-bundle). Prefer
    // video, but accept an audio report if it is the only one available.
    stats
        .iter()
        .filter_map(|(_, value)| {
            let row = value.get::<gst::Structure>().ok()?;
            if row.get::<WebRTCStatsType>("type").ok()? != WebRTCStatsType::RemoteInboundRtp {
                return None;
            }
            let ms = row.get::<f64>("round-trip-time").ok()? * 1000.;
            // Before the first sender report is acknowledged GStreamer returns 0.
            if !ms.is_finite() || ms <= 0. {
                return None;
            }
            let video = row.get::<&str>("kind").ok() == Some("video");
            let sequence = row
                .get::<&gst::StructureRef>("gst-rtpsource-stats")
                .ok()
                .and_then(|src| src.get::<u32>("rb-exthighestseq").ok());
            Some((
                video,
                RttSample {
                    ms,
                    ssrc: row.get("ssrc").ok(),
                    sequence,
                },
            ))
        })
        .max_by_key(|(video, _)| *video)
        .map(|(_, sample)| sample)
}

#[derive(Default)]
struct RttState {
    polling: bool,
    last: Option<(RttSample, Instant)>,
}

impl RttState {
    fn update(&mut self, sample: Option<RttSample>, now: Instant) {
        self.polling = false;
        if let Some(sample) = sample {
            if self.last.as_ref().is_none_or(|(last, _)| last != &sample) {
                self.last = Some((sample, now));
            }
        }
    }

    fn value(&self, now: Instant) -> Option<f64> {
        let (sample, at) = self.last.as_ref()?;
        (now.saturating_duration_since(*at) < Duration::from_secs(15)).then_some(sample.ms)
    }
}

/// One sampler per webrtcbin. A late reply cannot reach a replacement peer.
#[derive(Clone, Default)]
pub(crate) struct PeerRtt(Arc<Mutex<RttState>>);

impl PeerRtt {
    pub fn poll(&self, bin: &gst::Element) -> Option<f64> {
        let previous = {
            let mut state = self.0.lock();
            let value = state.value(Instant::now());
            if state.polling {
                return value;
            }
            state.polling = true;
            value
        };
        let state = self.0.clone();
        let promise = gst::Promise::with_change_func(move |reply| {
            let sample = reply.ok().flatten().and_then(remote_rtt);
            state.lock().update(sample, Instant::now());
        });
        bin.emit_by_name::<()>("get-stats", &[&None::<gst::Pad>, &promise]);
        previous
    }
}

#[derive(Default)]
struct Mean {
    sum: u64,
    count: u64,
}
impl Mean {
    fn record(&mut self, ns: u64) {
        self.sum = self.sum.saturating_add(ns);
        self.count += 1;
    }
    fn take_ms(&mut self) -> Option<f64> {
        let sample = std::mem::take(self);
        if sample.count == 0 {
            return None;
        }
        Some(sample.sum as f64 / sample.count as f64 / 1e6)
    }
}

#[derive(Default)]
pub struct Timing {
    capture: Mean,
    encode: Mean,
    pending: VecDeque<(gst::ClockTime, Instant)>,
}

pub fn running_time(pad: &gst::Pad, info: &gst::PadProbeInfo) -> Option<gst::ClockTime> {
    // Encoders can shift PTS and the segment origin together (e.g. x264).
    let pts = info.buffer()?.pts()?;
    let segment = pad.sticky_event::<gst::event::Segment>(0)?;
    segment
        .segment()
        .downcast_ref::<gst::ClockTime>()?
        .to_running_time(pts)
}

impl Timing {
    /// Measure before and after the selected encoder on the same running-time
    /// axis. Hardware tests and live diagnostics share these probes.
    pub fn watch_encoder(timing: &Arc<Mutex<Self>>, encoder: &gst::Element) {
        use std::sync::atomic::{AtomicU64, Ordering};
        let start = Instant::now();
        for (name, input) in [("sink", true), ("src", false)] {
            let Some(pad) = encoder.static_pad(name) else {
                continue;
            };
            let counter = AtomicU64::new(0);
            let timing = timing.clone();
            pad.add_probe(gst::PadProbeType::BUFFER, move |pad, info| {
                let now = Instant::now();
                if let Some(pts) = running_time(pad, info) {
                    if input {
                        timing.lock().enter(pts, now);
                    } else {
                        timing.lock().leave(pts, now);
                    }
                }
                let n = counter.fetch_add(1, Ordering::Relaxed) + 1;
                if n.is_multiple_of(60) {
                    let label = if input { "INPUT" } else { "OUTPUT" };
                    log::info!(
                        "Encoder {label}: {n} frames, {:.1} fps",
                        n as f64 / start.elapsed().as_secs_f64()
                    );
                }
                gst::PadProbeReturn::Ok
            });
        }
    }

    pub fn capture(&mut self, buffer: &gst::BufferRef) {
        for meta in buffer.iter_meta::<gst::ReferenceTimestampMeta>() {
            if meta
                .reference()
                .structure(0)
                .is_some_and(|s| s.name() == "timestamp/x-coordinator-capture")
            {
                if let Some(duration) = meta.duration() {
                    self.capture.record(duration.nseconds());
                }
                break;
            }
        }
    }

    pub fn enter(&mut self, pts: gst::ClockTime, at: Instant) {
        if self.pending.len() >= 64 {
            self.pending.pop_front();
        }
        self.pending.push_back((pts, at));
    }

    pub fn leave(&mut self, pts: gst::ClockTime, at: Instant) {
        if let Some(index) = self.pending.iter().position(|(key, _)| *key == pts) {
            if let Some((_, start)) = self.pending.remove(index) {
                self.encode
                    .record(at.saturating_duration_since(start).as_nanos() as u64);
            }
        }
    }

    pub fn report(&mut self, rtt_ms: Option<f64>) -> String {
        let capture = self.capture.take_ms();
        let encode = self.encode.take_ms();
        serde_json::json!({
            "type":"timing", "capture_ms":capture, "encode_ms":encode, "rtt_ms":rtt_ms
        })
        .to_string()
    }
}

#[test]
fn peer_rtt_uses_rtcp_video_in_milliseconds_and_expires_repeated_reports() {
    gst::init().unwrap();
    let report = |kind, rtt: f64, seq: u32| {
        gst::Structure::builder("stream")
            .field("type", WebRTCStatsType::RemoteInboundRtp)
            .field("kind", kind)
            .field("round-trip-time", rtt)
            .field("ssrc", 123u32)
            .field(
                "gst-rtpsource-stats",
                gst::Structure::builder("source")
                    .field("rb-exthighestseq", seq)
                    .build(),
            )
            .build()
    };
    let stats = |seq| {
        gst::Structure::builder("stats")
            .field("video", report("video", 0.0005, seq))
            .field("audio", report("audio", 0.005, seq))
            .build()
    };
    let mut state = RttState::default();
    let at = Instant::now();
    state.update(remote_rtt(&stats(10)), at);
    assert_eq!(state.value(at), Some(0.5));
    let later = at + Duration::from_secs(14);
    state.update(remote_rtt(&stats(10)), later);
    assert_eq!(state.value(later), Some(0.5));
    let expired = at + Duration::from_secs(15);
    assert_eq!(state.value(expired), None);
    state.update(remote_rtt(&stats(11)), expired);
    assert_eq!(state.value(expired), Some(0.5));
    assert_eq!(RttState::default().value(expired), None);
    for bad in [0., -1., f64::NAN, f64::INFINITY] {
        let report = gst::Structure::builder("stats")
            .field("video", report("video", bad, 20))
            .build();
        assert!(remote_rtt(&report).is_none());
    }
}

#[test]
fn matches_reordered_frames_and_expires_empty_windows() {
    gst::init().unwrap();
    let mut t = Timing::default();
    let start = Instant::now();
    for i in 0..70 {
        t.enter(gst::ClockTime::from_mseconds(i), start);
    }
    assert_eq!(t.pending.len(), 64);
    t.leave(
        gst::ClockTime::ZERO,
        start + std::time::Duration::from_secs(2),
    );
    for (i, ms) in [(69, 2), (67, 4)] {
        t.leave(
            gst::ClockTime::from_mseconds(i),
            start + std::time::Duration::from_millis(ms),
        );
    }
    let mut b = gst::Buffer::new();
    gst::ReferenceTimestampMeta::add(
        b.make_mut(),
        &gst::Caps::builder("timestamp/x-coordinator-capture").build(),
        gst::ClockTime::ZERO,
        gst::ClockTime::from_useconds(1250),
    );
    t.capture(&b);
    let read = |s: String| serde_json::from_str::<serde_json::Value>(&s).unwrap();
    let sample = read(t.report(Some(0.75)));
    assert_eq!(sample["rtt_ms"], 0.75);
    assert_eq!(sample["encode_ms"], 3.0);
    assert_eq!(sample["capture_ms"], 1.25);
    let empty = read(t.report(None));
    assert!(empty["rtt_ms"].is_null());
    assert!(empty["capture_ms"].is_null() && empty["encode_ms"].is_null());
}
