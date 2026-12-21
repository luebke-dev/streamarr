//! Native Wayland NV12 → Vulkan Video. The compositor owns the VkDevice.
//! A pipeline using the same physical GPU but a second VkDevice cannot use
//! these images. Check a real frame before handing a display to a game.
use crate::encoder::{Codec, VideoPreference, H264_MAX_WIDTH};
use anyhow::{anyhow, ensure, Context, Result};
use gst::prelude::*;
use gstreamer as gst;
use gstreamer_app as app;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use std::time::{Duration, Instant};

// This pinned AV1 encoder emits a single tile. AV1 limits the width of
// each tile to 4096 pixels, even on hardware that can encode wider frames.
const AV1_TILE_WIDTH: u32 = 4096;

impl Codec {
    fn name(self) -> &'static str {
        match self {
            Self::H264 => "h264",
            Self::Hevc => "h265",
            Self::Av1 => "av1",
        }
    }

    fn fits(self, width: u32) -> bool {
        match self {
            Self::H264 => width <= H264_MAX_WIDTH,
            Self::Av1 => width <= AV1_TILE_WIDTH,
            Self::Hevc => true,
        }
    }

    fn from_preference(preference: VideoPreference, width: u32) -> Option<Self> {
        let codec = match preference {
            VideoPreference::Hevc444 => return None, // NV12 is 4:2:0
            VideoPreference::Av1 => Self::Av1,
            VideoPreference::Hevc => Self::Hevc,
            VideoPreference::Auto if !Self::H264.fits(width) => Self::Hevc,
            VideoPreference::H264 | VideoPreference::Auto => Self::H264,
        };
        codec.fits(width).then_some(codec)
    }

    fn matches(self, name: &str) -> bool {
        let Some(id) = name
            .strip_prefix("vulkan")
            .and_then(|n| n.strip_prefix(self.name()))
            .and_then(|n| n.strip_suffix("enc"))
        else {
            return false;
        };
        id.is_empty()
            || id
                .strip_prefix("device")
                .is_some_and(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()))
    }
}

#[derive(Clone, Debug)]
pub(super) struct Encoder {
    codec: Codec,
    name: String,
}

impl Encoder {
    fn fragment(&self, bitrate: u32, fps: u32) -> String {
        let (options, caps) = match self.codec {
            Codec::H264 => ("b-frames=0", "video/x-h264,profile=constrained-baseline"),
            Codec::Hevc => ("b-frames=0", "video/x-h265,profile=main"),
            Codec::Av1 => (
                "gf-group-size=1",
                "video/x-av1,stream-format=obu-stream,alignment=tu",
            ),
        };
        format!("{} name=streamarr_vulkan rate-control=cbr bitrate={bitrate} idr-period={fps} {options} ! {caps} ! ", self.name)
    }
}

/// The encoder and downloader both mutate the image's layout. Never submit the
/// same image to independent queues in parallel. Additional or scaled clients
/// share one on-demand download before the native encoder sees the frame.
pub(crate) struct Direct {
    encoder: Encoder,
    busy: Arc<AtomicBool>,
}

impl Direct {
    pub fn name(&self) -> String {
        self.encoder.name.clone()
    }
    pub fn codec(&self) -> Codec {
        self.encoder.codec
    }
    pub fn fragment(&self, bitrate: u32, fps: u32) -> String {
        self.encoder.fragment(bitrate, fps)
    }
}

impl Drop for Direct {
    fn drop(&mut self) {
        self.busy.store(false, Ordering::Release);
    }
}

pub(super) fn candidates(node: &str) -> Vec<Encoder> {
    let Some(card) = std::path::Path::new(node)
        .file_name()
        .and_then(|p| p.to_str())
    else {
        return vec![];
    };
    let vendor = match std::fs::read_to_string(format!("/sys/class/drm/{card}/device/vendor"))
        .unwrap_or_default()
        .trim()
    {
        "0x10de" => "NVIDIA",
        "0x1002" => "AMD",
        "0x8086" => "Intel",
        _ => return vec![],
    };
    if gst::ElementFactory::find("vulkandownload").is_none()
        || !super::compositor::nv12_available("memory:VulkanImage")
    {
        return vec![];
    }
    let factories =
        gst::ElementFactory::factories_with_type(gst::ElementFactoryType::ENCODER, gst::Rank::NONE);
    [Codec::H264, Codec::Hevc, Codec::Av1]
        .into_iter()
        .filter(|codec| codec.rtp_available(|n| gst::ElementFactory::find(n).is_some()))
        .filter_map(|codec| {
            let factory = factories
                .iter()
                .filter(|f| codec.matches(f.name().as_str()))
                .find(|f| {
                    f.metadata(gst::ELEMENT_METADATA_LONGNAME).is_some_and(|n| {
                        !n.contains(" on ") || n.contains(&format!(" on {vendor}"))
                    })
                })?;
            Some(Encoder {
                codec,
                name: factory.name().to_string(),
            })
        })
        .collect()
}

pub fn inventory() -> Vec<String> {
    let mut encoders = vec![];
    for entry in std::fs::read_dir("/dev/dri")
        .into_iter()
        .flatten()
        .flatten()
    {
        if entry.file_name().to_string_lossy().starts_with("renderD") {
            if let Some(node) = entry.path().to_str() {
                encoders.extend(candidates(node).into_iter().map(|candidate| candidate.name));
            }
        }
    }
    encoders.sort();
    encoders.dedup();
    encoders
}

#[derive(Clone)]
struct Contexts([gst::Context; 2]);

impl Contexts {
    fn query(source: &gst::Element) -> Result<Self> {
        let pad = source.static_pad("src").context("missing compositor pad")?;
        let get = |kind: &str| {
            let mut query = gst::query::Context::new(kind);
            ensure!(pad.query(&mut query), "compositor did not provide {kind}");
            query
                .context_owned()
                .with_context(|| format!("empty {kind}"))
        };
        Ok(Self([
            get("gst.vulkan.instance")?,
            get("gst.vulkan.device")?,
        ]))
    }

    // gst_vulkan_ensure_element_device() explicitly queries upstream peers.
    // set_context alone would let it create an unrelated device.
    fn share(&self, pipeline: &gst::Pipeline, src: &app::AppSrc) -> Result<()> {
        let contexts = self.0.clone();
        let pad = src.static_pad("src").context("missing appsrc pad")?;
        for context in &contexts {
            pipeline.set_context(context);
        }
        pad.add_probe(gst::PadProbeType::QUERY_UPSTREAM, move |_, info| {
            if let Some(gst::QueryViewMut::Context(q)) = info.query_mut().map(|q| q.view_mut()) {
                if let Some(ctx) = contexts
                    .iter()
                    .find(|c| c.context_type() == q.context_type())
                {
                    q.set_context(ctx);
                    return gst::PadProbeReturn::Handled;
                }
            }
            gst::PadProbeReturn::Ok
        })
        .context("cannot provide Vulkan contexts")?;
        Ok(())
    }
}

/// A bounded single-frame conversion. Reused for previews, broadcasts and
/// secondary clients. No work is submitted without a consumer.
struct Conversion {
    pipeline: gst::Pipeline,
    source: app::AppSrc,
    sink: app::AppSink,
}

impl Drop for Conversion {
    fn drop(&mut self) {
        let _ = self.pipeline.set_state(gst::State::Null);
    }
}

impl Conversion {
    fn start(contexts: &Contexts, caps: &gst::CapsRef, fragment: &str) -> Result<Self> {
        let pipeline = gst::parse::launch(&format!(
            "appsrc name=input is-live=true format=time max-buffers=1 block=false leaky-type=downstream ! {fragment} appsink name=output sync=false async=false enable-last-sample=false max-buffers=1 drop=true"
        ))?.downcast::<gst::Pipeline>().map_err(|_| anyhow!("invalid conversion pipeline"))?;
        let source = pipeline
            .by_name("input")
            .and_then(|s| s.downcast::<app::AppSrc>().ok())
            .context("no conversion source")?;
        let sink = pipeline
            .by_name("output")
            .and_then(|s| s.downcast::<app::AppSink>().ok())
            .context("no conversion sink")?;
        contexts.share(&pipeline, &source)?;
        source.set_caps(Some(&caps.to_owned()));
        let conversion = Self {
            pipeline,
            source,
            sink,
        };
        conversion.pipeline.set_state(gst::State::Playing)?;
        Ok(conversion)
    }

    pub fn run(&self, input: &gst::Sample, timeout: gst::ClockTime) -> Result<gst::Sample> {
        self.source.push_sample(input)?;
        self.sink.try_pull_sample(timeout).ok_or_else(|| {
            if let Some(msg) = self
                .pipeline
                .bus()
                .and_then(|bus| bus.pop_filtered(&[gst::MessageType::Error]))
            {
                if let gst::MessageView::Error(err) = msg.view() {
                    return anyhow!("{}", err.error());
                }
            }
            anyhow!("timed out waiting for a converted frame")
        })
    }
}

/// Discard a failed download queue, including late frames. The native stream
/// must keep receiving fresh images while a secondary output recovers.
pub(super) struct Readback {
    contexts: Contexts,
    pipe: Option<Conversion>,
    retry_at: Instant,
}

impl Readback {
    pub fn read(
        &mut self,
        frame: &gst::Sample,
        timeout: gst::ClockTime,
    ) -> Result<Option<gst::Sample>> {
        if Instant::now() < self.retry_at {
            return Ok(None);
        }
        match self.transfer(frame, timeout) {
            Ok(cpu) => Ok(Some(cpu)),
            Err(error) => {
                self.pipe = None;
                self.retry_at = Instant::now() + Duration::from_secs(2);
                Err(error)
            }
        }
    }

    fn transfer(&mut self, frame: &gst::Sample, timeout: gst::ClockTime) -> Result<gst::Sample> {
        if self.pipe.is_none() {
            self.pipe = Some(Conversion::start(
                &self.contexts,
                frame.caps().context("missing readback caps")?,
                "vulkandownload ! video/x-raw,format=NV12 !",
            )?);
        }
        self.pipe
            .as_ref()
            .context("missing download pipeline")?
            .run(frame, timeout)
    }
}

pub(super) struct Device {
    contexts: Contexts,
    encoders: Vec<Encoder>,
    size: (u32, u32),
    busy: Arc<AtomicBool>,
}

impl Device {
    pub fn prepare(
        source: &gst::Element,
        sink: &app::AppSink,
        options: Vec<Encoder>,
        size: (u32, u32),
        fps: u32,
    ) -> Result<(Self, Readback)> {
        let timeout = gst::ClockTime::from_seconds(2);
        let sample = || {
            sink.try_pull_sample(timeout)
                .context("no Vulkan capture frame")
        };
        let first = sample()?;
        let caps = first.caps().context("missing Vulkan capture caps")?;
        ensure!(
            caps.features(0)
                .is_some_and(|f| f.contains("memory:VulkanImage")),
            "unexpected Vulkan capture memory"
        );
        let contexts = Contexts::query(source)?;
        let mut download = Readback {
            contexts: contexts.clone(),
            pipe: None,
            retry_at: Instant::now(),
        };
        let cpu = download.transfer(&first, timeout)?;
        ensure!(
            cpu.buffer().is_some_and(|b| b.map_readable().is_ok()),
            "Vulkan readback failed"
        );
        let mut encoders = vec![];
        for encoder in options {
            if !encoder.codec.fits(size.0) {
                continue;
            }
            let check = || -> Result<()> {
                let probe = Conversion::start(&contexts, caps, &encoder.fragment(10_000, fps))?;
                let output = probe.run(&sample()?, timeout)?;
                ensure!(
                    output.buffer().is_some_and(|b| b.size() > 0),
                    "empty encoded frame"
                );
                Ok(())
            };
            match check() {
                Ok(()) => encoders.push(encoder),
                Err(err) => log::warn!("{} unavailable at {size:?}: {err}", encoder.name),
            }
        }
        ensure!(!encoders.is_empty(), "no working Vulkan encoder");
        log::info!("Verified Vulkan Video at {size:?}: {encoders:?}");
        Ok((
            Self {
                contexts,
                encoders,
                size,
                busy: Arc::default(),
            },
            download,
        ))
    }

    pub fn reserve(&self, preference: VideoPreference, size: (u32, u32)) -> Option<Direct> {
        if self.size != size {
            return None;
        }
        let codec = Codec::from_preference(preference, size.0)?;
        let encoder = self.encoders.iter().find(|e| e.codec == codec)?.clone();
        self.busy
            .compare_exchange(false, true, Ordering::Acquire, Ordering::Relaxed)
            .ok()?;
        Some(Direct {
            encoder,
            busy: self.busy.clone(),
        })
    }

    pub fn supports(&self, codec: Codec) -> bool {
        self.encoders.iter().any(|e| e.codec == codec)
    }

    pub fn share(&self, pipeline: &gst::Pipeline, src: &app::AppSrc) -> Result<()> {
        self.contexts.share(pipeline, src)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn contexts() -> Contexts {
        gst::init().unwrap();
        Contexts([
            gst::Context::new("gst.vulkan.instance", true),
            gst::Context::new("gst.vulkan.device", true),
        ])
    }

    #[test]
    fn restrict_factories_to_registered_encoder_names() {
        assert!(Codec::Hevc.matches("vulkanh265enc"));
        assert!(Codec::H264.matches("vulkanh264device2enc"));
        assert!(Codec::Av1.matches("vulkanav1device12enc"));
        for invalid in [
            "vulkanh264deviceenc",
            "vulkanh264device-1enc",
            "vulkanh264dec",
            "vulkanh265enc",
            "vulkanh264enc ! x264enc",
        ] {
            assert!(!Codec::H264.matches(invalid));
        }
    }

    #[test]
    fn respect_chroma_width_and_client_constraints() {
        use VideoPreference::*;
        assert_eq!(Codec::from_preference(Auto, 1920), Some(Codec::H264));
        assert_eq!(Codec::from_preference(Auto, 5120), Some(Codec::Hevc));
        assert_eq!(Codec::from_preference(Hevc444, 1920), None);
        assert_eq!(Codec::from_preference(H264, 5120), None);
        assert_eq!(Codec::from_preference(Av1, 4096), Some(Codec::Av1));
        assert_eq!(Codec::from_preference(Av1, 5120), None);
    }

    #[test]
    fn direct_stream_is_exclusive_and_reusable_after_disconnect() {
        let size = (1920, 1080);
        let device = Device {
            contexts: contexts(),
            encoders: vec![Encoder {
                codec: Codec::Av1,
                name: "vulkanav1enc".into(),
            }],
            size,
            busy: Arc::default(),
        };
        assert!(!device.supports(Codec::Hevc));
        let preference = VideoPreference::from_client("hevc,av1,h264", |c| device.supports(c));
        assert_eq!(preference, VideoPreference::Av1);
        assert!(device.reserve(preference, (1280, 720)).is_none());
        assert!(device.reserve(VideoPreference::Hevc, size).is_none());
        let first = device.reserve(preference, size).unwrap();
        assert!(first.fragment(12_000, 60).contains("gf-group-size=1"));
        assert!(device.reserve(preference, size).is_none());
        drop(first);
        assert!(device.reserve(preference, size).is_some());
    }

    #[test]
    fn upstream_queries_receive_the_original_device_and_instance() {
        let contexts = contexts();
        let pipeline = gst::Pipeline::new();
        let src = app::AppSrc::builder().build();
        let sink = gst::ElementFactory::make("fakesink").build().unwrap();
        pipeline
            .add_many([src.upcast_ref::<gst::Element>(), &sink])
            .unwrap();
        src.link(&sink).unwrap();
        contexts.share(&pipeline, &src).unwrap();
        let pad = sink.static_pad("sink").unwrap();
        for context in contexts.0 {
            let mut query = gst::query::Context::new(context.context_type());
            assert!(pad.peer_query(&mut query));
            assert_eq!(query.context_owned().unwrap().as_ptr(), context.as_ptr());
        }
        let mut unrelated = gst::query::Context::new("gst.cuda.context");
        pad.peer_query(&mut unrelated);
        assert!(unrelated.context_owned().is_none());
    }
}
