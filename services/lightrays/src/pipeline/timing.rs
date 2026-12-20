//! One window per receiver. Samples contain only timestamps, never pixel data.
use gst::prelude::*;
use gstreamer as gst;
use std::collections::VecDeque;
use std::time::Instant;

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
        (sample.count != 0).then(|| sample.sum as f64 / sample.count as f64 / 1e6)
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
    pub fn capture(&mut self, buffer: &gst::BufferRef) {
        for meta in buffer.iter_meta::<gst::ReferenceTimestampMeta>() {
            if meta
                .reference()
                .structure(0)
                .is_some_and(|s| s.name() == "timestamp/x-lightrays-capture")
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

    pub fn report(&mut self) -> String {
        let capture = self.capture.take_ms();
        let encode = self.encode.take_ms();
        serde_json::json!({"type":"timing","capture_ms":capture,"encode_ms":encode}).to_string()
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
        &gst::Caps::builder("timestamp/x-lightrays-capture").build(),
        gst::ClockTime::ZERO,
        gst::ClockTime::from_useconds(1250),
    );
    t.capture(&b);
    let read = |s: String| serde_json::from_str::<serde_json::Value>(&s).unwrap();
    let sample = read(t.report());
    assert_eq!(sample["encode_ms"], 3.0);
    assert_eq!(sample["capture_ms"], 1.25);
    let empty = read(t.report());
    assert!(empty["capture_ms"].is_null() && empty["encode_ms"].is_null());
}
