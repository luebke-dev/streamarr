//! Low-latency, video-only sampling of a running (or parked) compositor.
//! No WebRTC peer, controller, audio stream or session keepalive.
use super::{fit_output, StreamSession};
use crate::pipeline::{bridge::Frames, video};
use anyhow::{ensure, Context, Result};
use gst::prelude::*;
use gstreamer as gst;
use gstreamer_app as app;
use std::time::{Duration, Instant};
use tokio::sync::broadcast;

pub(crate) fn dimensions(source: (u32, u32), width: u32) -> (u32, u32) {
    fit_output(source.0, source.1, Some((width, width * 9 / 16)))
}

pub(crate) type Packet = std::sync::Arc<Vec<u8>>;

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) struct Profile {
    pub width: u32,
    pub fps: u32,
}

impl Profile {
    fn bitrate(self) -> u32 {
        // Leave headroom for the interactive stream. Keep text sharp on a
        // narrow display even when object-fit crops an ultrawide source.
        let kbps = match self.width {
            ..=1280 => 5_000,
            1281..=1920 => 8_000,
            _ => 12_000,
        };
        (kbps * self.fps / 30).clamp(1_200, 12_000)
    }

    pub fn publish(
        self,
        stream: StreamSession,
        tx: broadcast::Sender<Packet>,
        hardware_only: bool,
    ) -> Result<()> {
        let mut encoder = Encoder::new(
            &stream.frames,
            stream.compositor_size(),
            self,
            hardware_only,
        )?;
        let interval = Duration::from_secs_f64(1.0 / self.fps as f64);
        let mut next = Instant::now();
        while tx.receiver_count() > 0 {
            let frame = stream.latest_frame().context("preview source stopped")?;
            if tx.send(encoder.encode(&frame)?).is_err() {
                break;
            }
            // Sample the newest frame. A slow encoder must never build a
            // queue on the compositor or run a burst to catch up.
            next = (next + interval).max(Instant::now());
            std::thread::sleep(next.saturating_duration_since(Instant::now()));
        }
        Ok(())
    }
}

struct Encoder {
    pipeline: gst::Pipeline,
    src: app::AppSrc,
    sink: app::AppSink,
    fps: u32,
    input: Option<gst::Caps>,
}

impl Encoder {
    fn new(
        frames: &Frames,
        source: (u32, u32),
        profile: Profile,
        hardware_only: bool,
    ) -> Result<Self> {
        let size = dimensions(source, profile.width);
        let plan = video::Plan::preview(frames, size, profile.fps, profile.bitrate());
        ensure!(
            !hardware_only || plan.encoder_name != "x264enc",
            "software previews disabled"
        );
        let graph = format!(
            "appsrc name=preview is-live=true do-timestamp=true format=time max-buffers=1 block=false \
             ! {} h264parse \
             ! video/x-h264,stream-format=avc,alignment=au \
             ! appsink name=encoded max-buffers=1 sync=false enable-last-sample=false",
            plan.fragment
        );
        let pipeline = gst::parse::launch(&graph)?
            .downcast::<gst::Pipeline>()
            .ok()
            .context("preview pipeline")?;
        if plan.encoder_name == "x264enc" {
            video::encoder_element(&pipeline, "x264enc")
                .context("missing preview encoder")?
                .set_property("threads", 2u32);
        }
        let src = pipeline
            .by_name("preview")
            .and_then(|e| e.downcast::<app::AppSrc>().ok())
            .context("preview source")?;
        let sink = pipeline
            .by_name("encoded")
            .and_then(|e| e.downcast::<app::AppSink>().ok())
            .context("preview output")?;
        frames.bind(&pipeline, &src, false)?;
        let encoder = Self {
            pipeline,
            src,
            sink,
            fps: profile.fps,
            input: None,
        };
        encoder.pipeline.set_state(gst::State::Playing)?;
        Ok(encoder)
    }

    fn encode(&mut self, frame: &gst::Sample) -> Result<Packet> {
        let caps = frame.caps().context("missing compositor caps")?;
        if self.input.as_deref() != Some(caps) {
            let mut input = caps.to_owned();
            let original = input.clone();
            input
                .make_mut()
                .set("framerate", gst::Fraction::new(self.fps as i32, 1));
            self.src.set_caps(Some(&input));
            self.input = Some(original);
        }
        // Keep the shared pixels and device memory, but use the preview
        // clock. The game can run at a different and changing frame rate.
        let mut copy = frame.buffer().context("missing pixels")?.copy();
        let header = copy.make_mut();
        header.set_pts(None);
        header.set_dts(None);
        header.set_duration(gst::ClockTime::SECOND / self.fps as u64);
        self.src.push_buffer(copy)?;
        let sample = self
            .sink
            .try_pull_sample(gst::ClockTime::from_mseconds(750))
            .context("no preview frame")?;
        let data = sample.buffer().context("missing encoded buffer")?;
        ensure!(
            data.size() > 0 && data.size() <= 3 * 1024 * 1024,
            "unexpected access unit length"
        );
        // A two-byte big-endian length and the AVC decoder configuration
        // precede each random access point. Inter frames have zero length.
        // This lets WebKit, too, initialize from any keyframe on a shared feed.
        let mut packet = Vec::with_capacity(data.size() + 64);
        if data.flags().contains(gst::BufferFlags::DELTA_UNIT) {
            packet.extend_from_slice(&0u16.to_be_bytes());
        } else {
            let config = sample
                .caps()
                .and_then(|caps| caps.structure(0))
                .context("missing preview caps")?
                .get::<gst::Buffer>("codec_data")?;
            ensure!(
                (7..=4096).contains(&config.size()),
                "invalid AVC configuration"
            );
            packet.extend_from_slice(&(config.size() as u16).to_be_bytes());
            packet.extend_from_slice(config.map_readable()?.as_slice());
        }
        packet.extend_from_slice(data.map_readable()?.as_slice());
        Ok(packet.into())
    }
}

impl Drop for Encoder {
    fn drop(&mut self) {
        let _ = self.pipeline.set_state(gst::State::Null);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mobile_uses_less_bandwidth_at_the_same_resolution() {
        let hd = Profile {
            width: 1280,
            fps: 30,
        };
        let wide = Profile { width: 2560, ..hd };
        assert!(hd.bitrate() < wide.bitrate());
        assert!(Profile { fps: 12, ..wide }.bitrate() < wide.bitrate());
        assert_eq!(dimensions((5120, 1440), wide.width), (2560, 720));
        assert_eq!(dimensions((960, 540), wide.width), (960, 540));
    }

    #[test]
    #[ignore = "requires GStreamer's x264enc and h264parse (available in the Coordinator image)"]
    fn preview_keyframes_are_independently_decodable() {
        gst::init().unwrap();
        let profile = Profile {
            width: 1280,
            fps: 12,
        };
        let info =
            gstreamer_video::VideoInfo::builder(gstreamer_video::VideoFormat::Bgra, 640, 360)
                .fps(gst::Fraction::new(120, 1))
                .build()
                .unwrap();
        let sample = gst::Sample::builder()
            .caps(&info.to_caps().unwrap())
            .buffer(&gst::Buffer::from_slice(vec![64u8; info.size()]))
            .build();
        let mut encoder = Encoder::new(&Frames::default(), (640, 360), profile, false).unwrap();
        for index in 0..=profile.fps {
            let frame = encoder.encode(&sample).unwrap();
            let key = index % profile.fps == 0;
            let length = u16::from_be_bytes([frame[0], frame[1]]) as usize;
            assert_eq!(length != 0, key);
            if key {
                assert!(length >= 7 && length + 6 < frame.len());
                assert_eq!(frame[2], 1);
                assert!(frame[7] & 31 > 0);
            }
        }
        assert_eq!(
            sample
                .caps()
                .unwrap()
                .structure(0)
                .unwrap()
                .get::<gst::Fraction>("framerate")
                .unwrap(),
            gst::Fraction::new(120, 1)
        );
    }
}
