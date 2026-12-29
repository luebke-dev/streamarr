//! Select capture, scaling and the video encoder once per peer.
use super::{bridge::Frames, vulkan::Direct};
use crate::pipeline::encoder::{
    build_encoder_pipeline, Codec, VideoPreference, VideoUse, H264_MAX_WIDTH,
};
use gst::prelude::*;
use gstreamer as gst;

pub struct Plan {
    pub encoder_name: String,
    pub codec: Codec,
    pub size: (u32, u32),
    pub fragment: String,
    pub tunable: bool,
    pub direct: Option<Direct>,
}

impl Plan {
    pub fn new(
        frames: &Frames,
        preference: VideoPreference,
        (width, height): (u32, u32),
        fps: u32,
        bitrate_kbps: u32,
        busy: bool,
    ) -> Self {
        let direct = frames.reserve(preference, (width, height));
        Self::build(
            frames,
            preference,
            (width, height),
            fps,
            bitrate_kbps,
            VideoUse::Interactive { busy },
            direct,
        )
    }

    /// Preview readers sample the compositor. Never take the native Vulkan
    /// encoder slot that the next interactive player may need to resume.
    pub fn preview(frames: &Frames, size: (u32, u32), fps: u32, bitrate_kbps: u32) -> Self {
        Self::build(
            frames,
            VideoPreference::H264,
            size,
            fps,
            bitrate_kbps,
            VideoUse::Preview,
            None,
        )
    }

    fn build(
        frames: &Frames,
        preference: VideoPreference,
        (width, height): (u32, u32),
        fps: u32,
        bitrate_kbps: u32,
        usage: VideoUse,
        direct: Option<Direct>,
    ) -> Self {
        let (encoder_name, codec) = if let Some(vk) = direct.as_ref() {
            (vk.name(), vk.codec())
        } else {
            preference.select(width, |n| frames.adapter().available(n))
        };
        let full = preference == VideoPreference::Hevc444 && encoder_name == "nvh265enc";
        // A fixed downstream size absorbs transient caps during resolution
        // changes. The native Vulkan path only accepts an exact size match.
        let (out_w, out_h) = if codec == Codec::H264 && width > H264_MAX_WIDTH {
            let scale = H264_MAX_WIDTH as f64 / width as f64;
            let scaled_h = ((height as f64 * scale) as u32) & !1; // even number
            log::info!(
                "Scaling {}x{} → {}x{} for H.264 compatibility",
                width,
                height,
                H264_MAX_WIDTH,
                scaled_h
            );
            (H264_MAX_WIDTH, scaled_h)
        } else {
            (width, height)
        };
        let nv = matches!(
            encoder_name.as_str(),
            "nvav1enc" | "nvh265enc" | "nvh264enc"
        );
        let cuda = nv
            && !full
            && std::env::var_os("COORDINATOR_DISABLE_CUDA_CONVERT").is_none()
            && ["cudaupload", "cudaconvertscale"]
                .iter()
                .all(|n| gst::ElementFactory::find(n).is_some());
        let scale_fragment = if cuda || direct.is_some() {
            String::new()
        } else {
            let download = if frames.cuda_capture() {
                "cudadownload ! video/x-raw ! "
            } else {
                ""
            };
            format!("{download}videoscale ! capsfilter name=streamarr_size caps=\"video/x-raw,width={out_w},height={out_h},pixel-aspect-ratio=1/1\" ! ")
        };
        let encoder_fragment = if let Some(vk) = direct.as_ref() {
            vk.fragment(bitrate_kbps, fps)
        } else if nv {
            crate::pipeline::encoder::nv_video(
                &encoder_name,
                bitrate_kbps,
                fps,
                full,
                cuda.then_some((out_w, out_h)),
                usage,
            )
        } else {
            build_encoder_pipeline(&encoder_name, bitrate_kbps, fps, codec == Codec::Hevc)
        };
        let encoder_fragment = if cuda && frames.cuda_capture() {
            encoder_fragment
                .strip_prefix("cudaupload ! ")
                .unwrap_or(&encoder_fragment)
        } else {
            &encoder_fragment
        };
        let adapter = frames.adapter();
        Self {
            encoder_name: adapter.factory(&encoder_name).to_owned(),
            codec,
            size: (out_w, out_h),
            fragment: adapter.map_pipeline(format!("{scale_fragment}{encoder_fragment}")),
            tunable: nv || direct.is_some(),
            direct,
        }
    }
}

pub fn tunable_encoder(pipeline: &gst::Pipeline) -> Option<gst::Element> {
    pipeline
        .by_name("streamarr_nvenc")
        .or_else(|| pipeline.by_name("streamarr_vulkan"))
}

/// Locate the encoder for timing measurements, including fixed bitrate and software paths.
pub fn encoder_element(pipeline: &gst::Pipeline, encoder_name: &str) -> Option<gst::Element> {
    tunable_encoder(pipeline).or_else(|| {
        pipeline
            .iterate_elements()
            .into_iter()
            .flatten()
            .find(|element| {
                element
                    .factory()
                    .is_some_and(|factory| factory.name() == encoder_name)
            })
    })
}

/// Keep the wire format identical for native and scaled receivers.
pub fn packetizer(codec: Codec) -> (&'static str, &'static str) {
    match codec {
        Codec::Av1 => (
            "av1parse ! rtpav1pay pt=96",
            "application/x-rtp,media=video,encoding-name=AV1,payload=96",
        ),
        Codec::Hevc => (
            "h265parse config-interval=-1 ! rtph265pay aggregate-mode=zero-latency config-interval=-1 pt=96",
            "application/x-rtp,media=video,encoding-name=H265,payload=96",
        ),
        Codec::H264 => (
            "h264parse config-interval=-1 ! rtph264pay aggregate-mode=zero-latency config-interval=-1 pt=96",
            "application/x-rtp,media=video,encoding-name=H264,payload=96",
        ),
    }
}
