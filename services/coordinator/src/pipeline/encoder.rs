//! Video encoder selection and pipeline-fragment construction.
//!
//! Pure logic that doesn't touch session state. Auto-detection probes
//! GStreamer for available encoder factories and prefers hardware
//! variants; pipeline assembly returns a string fragment ready to splice
//! into a `gst::parse::launch` call.
//!
//! The desktop can opt into HEVC for ultrawide displays. Browser clients
//! default to H.264 with scaling beyond the hardware width limit.

use gstreamer as gst;

// ── H.264 encoders (max ~4096px width for VA-API) ──
const H264_ENCODERS: &[&str] = &["vah264enc", "vah264lpenc", "nvh264enc", "x264enc"];

// ── H.265/HEVC encoders (supports up to 8192px width) ──
const H265_ENCODERS: &[&str] = &["vah265enc", "nvh265enc", "x265enc"];

/// Maximum width supported by H.264 hardware encoders (VA-API / NVENC).
pub const H264_MAX_WIDTH: u32 = 4096;

/// Detect the best available H.264 encoder element.
pub fn detect_h264_encoder() -> Option<String> {
    if gst::init().is_err() {
        return None;
    }
    for &name in H264_ENCODERS {
        if gst::ElementFactory::find(name).is_some() {
            log::info!("Detected H.264 encoder: {}", name);
            return Some(name.to_string());
        }
    }
    log::error!("No H.264 encoder found");
    None
}

/// Detect the best available H.265/HEVC encoder element.
pub fn detect_h265_encoder() -> Option<String> {
    if gst::init().is_err() {
        return None;
    }
    for &name in H265_ENCODERS {
        if gst::ElementFactory::find(name).is_some() {
            log::info!("Detected H.265 encoder: {}", name);
            return Some(name.to_string());
        }
    }
    None
}

/// Encoded format on the wire, independent of the capture and encoder APIs.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Codec {
    H264,
    Hevc,
    Av1,
}

impl Codec {
    pub fn rtp_available(self, available: impl Fn(&str) -> bool) -> bool {
        let required = match self {
            Self::Av1 => ["av1parse", "rtpav1pay"],
            Self::Hevc => ["h265parse", "rtph265pay"],
            Self::H264 => ["h264parse", "rtph264pay"],
        };
        required.into_iter().all(available)
    }

    pub fn nv_available(self, available: impl Fn(&str) -> bool) -> bool {
        let encoder = match self {
            Self::Av1 => "nvav1enc",
            Self::Hevc => "nvh265enc",
            Self::H264 => "nvh264enc",
        };
        available(encoder) && self.rtp_available(available)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum VideoPreference {
    H264,
    Auto,
    Hevc,
    Av1,
    Hevc444,
}

impl VideoPreference {
    pub fn from_header(value: Option<&[u8]>) -> Self {
        match value {
            Some(b"1") => Self::Auto,
            Some(b"force") => Self::Hevc,
            Some(b"av1") => Self::Av1,
            Some(b"444") => Self::Hevc444,
            _ => Self::H264,
        }
    }

    pub fn from_client(codecs: &str, available: impl Fn(Codec) -> bool) -> Self {
        for codec in codecs.split(',') {
            match codec {
                "av1" if available(Codec::Av1) => return Self::Av1,
                "hevc" if available(Codec::Hevc) => return Self::Hevc,
                "h264" => break,
                _ => {}
            }
        }
        Self::H264
    }

    pub fn select(self, width: u32, available: impl Fn(&str) -> bool) -> (String, Codec) {
        if self == Self::Av1 && Codec::Av1.nv_available(&available) {
            return ("nvav1enc".into(), Codec::Av1);
        }
        if self == Self::Hevc444 && available("nvh265enc") {
            return ("nvh265enc".into(), Codec::Hevc);
        }
        if self != Self::H264 && (self != Self::Auto || width > H264_MAX_WIDTH) {
            if let Some(&name) = H265_ENCODERS
                .iter()
                .find(|&&n| n != "x265enc" && available(n))
            {
                return (name.to_owned(), Codec::Hevc);
            }
        }
        (
            H264_ENCODERS
                .iter()
                .find(|&&n| available(n))
                .unwrap_or(&"x264enc")
                .to_string(),
            Codec::H264,
        )
    }
}

#[test]
fn respects_client_codecs_and_missing_plugins() {
    use VideoPreference::*;
    assert_eq!(
        VideoPreference::from_client("av1,h264", |c| c.nv_available(|p| p != "av1parse")),
        H264
    );
    assert_eq!(
        VideoPreference::from_client("av1,hevc", |c| c.nv_available(|p| p != "rtpav1pay")),
        Hevc
    );
    assert_eq!(VideoPreference::from_client("av1,hevc", |_| true), Av1);
    assert_eq!(
        VideoPreference::from_client("bogus,h264,av1", |_| true),
        H264
    );
}

pub fn nv_pipeline(codec: &str, bitrate: u32, fps: u32, full_chroma: bool) -> String {
    nv_video(
        codec,
        bitrate,
        fps,
        full_chroma,
        None,
        VideoUse::Interactive { busy: false },
    )
}

#[derive(Clone, Copy)]
pub enum VideoUse {
    Interactive { busy: bool },
    Preview,
}

pub fn nv_video(
    codec: &str,
    bitrate: u32,
    fps: u32,
    full_chroma: bool,
    cuda_size: Option<(u32, u32)>,
    usage: VideoUse,
) -> String {
    let (format, caps) = match (codec, full_chroma) {
        ("nvh264enc", _) => ("NV12", "video/x-h264,profile=constrained-baseline"),
        ("nvav1enc", _) => ("NV12", "video/x-av1,stream-format=obu-stream,alignment=tu"),
        ("nvh265enc", true) => ("Y444", "video/x-h265,profile=main-444"),
        ("nvh265enc", false) => ("NV12", "video/x-h265,profile=main"),
        _ => unreachable!(),
    };
    let input = match cuda_size {
        Some((w,h)) => format!("cudaupload ! cudaconvertscale ! capsfilter name=streamarr_size caps=\"video/x-raw(memory:CUDAMemory),format={format},width={w},height={h},pixel-aspect-ratio=1/1\""),
        None => format!("videoconvert n-threads=4 ! video/x-raw,format={format}"),
    };
    // At low latency an IDR must fit in a few frames' budget. Repeating
    // it every second briefly blurs fine detail, even on a static screen.
    // WebRTC can request recovery frames. Shared preview readers need
    // periodic entry points because they can join an existing feed.
    let (preset, gop) = match usage {
        VideoUse::Interactive { busy } => (if busy { "p2" } else { "p4" }, -1),
        VideoUse::Preview => ("p2", fps.max(1) as i32),
    };
    let buffer = bitrate.saturating_mul(2).div_ceil(fps.max(1)).max(1);
    format!("{input} ! {codec} bitrate={bitrate} gop-size={gop} vbv-buffer-size={buffer} name=streamarr_nvenc zerolatency=true rc-lookahead=0 preset={preset} tune=ultra-low-latency spatial-aq=true multi-pass=two-pass-quarter bframes=0 strict-gop=true rc-mode=cbr ! {caps} ! ")
}

/// Pick the best encoder for the given width.
///
/// H.265 is not supported by most browsers via WebRTC (Firefox, Chrome
/// only behind flags), so we always use H.264 for maximum compatibility.
/// When the width exceeds the H.264 limit the video is scaled down by a
/// `videoscale` element added by the caller.
/// Build the pre-processing + encoder GStreamer fragment.
pub fn build_encoder_pipeline(encoder: &str, bitrate: u32, fps: u32, is_h265: bool) -> String {
    if is_h265 {
        return build_h265_encoder_pipeline(encoder, bitrate, fps);
    }
    match encoder {
        "vah264enc" => format!(
            "vapostproc ! \
             vah264enc rate-control=cbr bitrate={bitrate} key-int-max={fps} \
             ref-frames=1 b-frames=0 target-usage=7 ! \
             video/x-h264,profile=constrained-baseline ! "
        ),
        "vah264lpenc" => format!(
            // Intel low-power H.264 encoder on UHD 770 only exposes CQP rate
            // control (no CBR/VBR). Without explicit QPs the encoder default
            // produces uncontrolled bitrate spikes at higher resolutions —
            // WebRTC backpressures the encoder, push_sample blocks, picture
            // goes black. With moderate CQP values the stream stays inside
            // ~10 Mbps for typical content at 4096x1152.
            "videoconvert n-threads=4 ! video/x-raw,format=NV12 ! \
             vapostproc ! \
             vah264lpenc rate-control=cqp qpi=26 qpp=28 \
                         key-int-max={fps} target-usage=7 \
                         b-frames=0 ref-frames=1 \
                         mbbrc=auto ! \
             video/x-h264,profile=constrained-baseline ! "
        ),
        "nvh264enc" => nv_pipeline(encoder, bitrate, fps, false),
        _ => format!(
            "videoconvert ! video/x-raw,format=I420 ! \
             x264enc tune=zerolatency bitrate={bitrate} speed-preset=ultrafast \
             key-int-max={fps} bframes=0 threads=0 ! \
             video/x-h264,stream-format=byte-stream,profile=constrained-baseline ! "
        ),
    }
}

/// Build H.265/HEVC encoder pipeline fragment.
fn build_h265_encoder_pipeline(encoder: &str, bitrate: u32, fps: u32) -> String {
    match encoder {
        "vah265enc" => format!(
            "vapostproc ! \
             vah265enc rate-control=cbr bitrate={bitrate} key-int-max={fps} \
             ref-frames=1 b-frames=0 target-usage=7 ! \
             video/x-h265,profile=main ! "
        ),
        "nvh265enc" => nv_pipeline(encoder, bitrate, fps, false),
        _ => format!(
            "videoconvert ! video/x-raw,format=I420 ! \
             x265enc tune=zerolatency bitrate={bitrate} speed-preset=ultrafast \
             key-int-max={fps} option-string=\"bframes=0\" ! \
             video/x-h265,profile=main ! "
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gpu_path_preserves_dimensions_and_budget() {
        let path = nv_video(
            "nvav1enc",
            15000,
            60,
            false,
            Some((2404, 1080)),
            VideoUse::Interactive { busy: true },
        );
        assert!(path.contains("CUDAMemory),format=NV12,width=2404,height=1080"));
        assert!(path.contains("vbv-buffer-size=500") && path.contains("preset=p2"));
        assert!(path.contains("gop-size=-1 "));
        assert!(!path.contains("videoconvert"));
    }

    #[test]
    fn preview_keeps_one_entry_point_per_second_even_on_a_busy_gpu() {
        for fps in [12, 30] {
            let path = nv_video("nvh264enc", 6000, fps, false, None, VideoUse::Preview);
            assert!(path.contains(&format!("gop-size={fps} ")));
            assert!(path.contains("preset=p2"));
        }
    }

    #[test]
    fn nvenc_uses_nv12_and_modern_presets() {
        for (name, hevc) in [("nvh264enc", false), ("nvh265enc", true)] {
            let pipeline = build_encoder_pipeline(name, 6000, 60, hevc);
            assert!(pipeline.contains("format=NV12"));
            assert!(pipeline.contains("gop-size=-1 vbv-buffer-size=200 "));
            assert!(pipeline.contains("name=streamarr_nvenc zerolatency=true rc-lookahead=0 preset=p4 tune=ultra-low-latency spatial-aq=true multi-pass=two-pass-quarter bframes=0 strict-gop=true"));
        }
    }

    #[test]
    fn x264enc_fragment_uses_constrained_baseline_and_bitrate() {
        let frag = build_encoder_pipeline("x264enc", 5000, 60, false);
        assert!(frag.contains("x264enc"));
        assert!(frag.contains("bitrate=5000"));
        assert!(frag.contains("key-int-max=60"));
        assert!(frag.contains("profile=constrained-baseline"));
    }

    #[test]
    fn vah264lpenc_fragment_drops_bitrate_for_cqp() {
        // The Intel low-power encoder uses CQP — passing a bitrate to it
        // would silently be ignored; the fragment must not include one.
        let frag = build_encoder_pipeline("vah264lpenc", 5000, 60, false);
        assert!(frag.contains("vah264lpenc"));
        assert!(frag.contains("rate-control=cqp"));
        assert!(!frag.contains("bitrate=5000"));
    }

    #[test]
    fn h265_branch_is_taken_when_requested() {
        let frag = build_encoder_pipeline("x265enc", 4000, 30, true);
        assert!(frag.contains("x265enc"));
        assert!(frag.contains("video/x-h265"));
    }

    #[test]
    fn restrict_selection_to_the_requested_adapter() {
        let nvidia = |n: &str| n.starts_with("nv") || n == "av1parse" || n == "rtpav1pay";
        assert_eq!(VideoPreference::H264.select(1920, nvidia).0, "nvh264enc");
        assert_eq!(VideoPreference::Av1.select(1920, nvidia).0, "nvav1enc");
        assert_eq!(
            VideoPreference::Hevc.select(1920, |n| n == "vah265enc").0,
            "vah265enc"
        );
        assert_eq!(
            VideoPreference::Auto.select(5120, |n| n == "x264enc").0,
            "x264enc"
        );
    }

    #[test]
    fn select_encoder_falls_back_to_software_when_nothing_detected() {
        // In the test environment GStreamer factories aren't usually
        // registered; the function must still produce a usable name.
        let (name, codec) = VideoPreference::H264.select(1920, |_| false);
        assert_eq!(name, "x264enc");
        assert_eq!(codec, Codec::H264);
    }
}

#[test]
fn desktop_codec_negotiation() {
    assert_eq!(VideoPreference::from_header(None), VideoPreference::H264);
    assert_eq!(
        VideoPreference::from_header(Some(b"1")),
        VideoPreference::Auto
    );
    assert_eq!(
        VideoPreference::from_header(Some(b"av1")),
        VideoPreference::Av1
    );
    assert_eq!(
        VideoPreference::from_header(Some(b"444")),
        VideoPreference::Hevc444
    );
    let av1 = nv_pipeline("nvav1enc", 72000, 60, false);
    assert!(av1.contains("format=NV12") && av1.contains("alignment=tu"));
    let full = nv_pipeline("nvh265enc", 108000, 60, true);
    assert!(full.contains("format=Y444") && full.contains("profile=main-444"));
}
