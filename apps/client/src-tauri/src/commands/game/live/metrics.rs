use super::{gst, LiveStats};

#[derive(Default)]
pub(super) struct Network {
    seq: Option<u16>,
    pub(super) received: u64,
    pub(super) bytes: u64,
    pub(super) lost: u64,
}
impl Network {
    /// A new transport starts a new RTP sequence while session totals survive.
    pub(super) fn reset_sequence(&mut self) {
        self.seq = None;
    }

    pub(super) fn record(&mut self, seq: u16, size: u64) {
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
    n.reset_sequence();
    n.record(30000, 50);
    assert_eq!((n.bytes, n.lost, n.received), (650, 1, 6));
}

#[derive(Default)]
pub(super) struct ReceiverMetrics {
    pending: std::collections::VecDeque<(gst::ClockTime, std::time::Instant)>,
    total_ms: f64,
    samples: u32,
    pub(super) rtt: Option<f64>,
    pub(super) jitter: Option<f64>,
}

impl ReceiverMetrics {
    pub(super) fn frame(&mut self, input: bool, pts: gst::ClockTime, now: std::time::Instant) {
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
    pub(super) fn take_decode_ms(&mut self) -> f64 {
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
pub(super) struct DisplayMeter {
    last: Option<std::time::Instant>,
    intervals: Vec<f64>,
    cost: f64,
    count: u64,
    connections: u32,
}
impl DisplayMeter {
    pub(super) fn present(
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
    pub(super) fn publish(&mut self, elapsed: f64, decoded: u64, rates: &mut LiveStats) {
        rates.render_fps = self.count as f64 / elapsed;
        rates.render_ms = match self.count {
            0 => None,
            count => Some(self.cost / count as f64),
        };
        self.intervals.sort_unstable_by(f64::total_cmp);
        rates.frame_p95 = self
            .intervals
            .get((self.intervals.len() * 95).div_ceil(100).saturating_sub(1))
            .copied();
        rates.render_skipped = decoded.saturating_sub(rates.rendered + 1);
        self.reset_window();
    }
    pub(super) fn reset_window(&mut self) {
        self.intervals.clear();
        self.count = 0;
        self.cost = 0.;
    }
}
