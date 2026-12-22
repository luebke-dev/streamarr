//! One compositor sink, independently paced encoders. A slow or disconnected
//! receiver must never stall the compositor or steal frames from another peer.
use super::vulkan::{self, Direct};
use crate::pipeline::encoder::{Codec, VideoPreference};
use anyhow::{Context, Result};
use gst::prelude::*;
use gstreamer as gst;
use gstreamer_app as app;
use parking_lot::{Condvar, Mutex};
use std::sync::{mpsc, Arc, OnceLock};
use std::time::{Duration, Instant};

#[derive(Clone, Default)]
pub struct Frames(Arc<Shared>);

#[derive(Default)]
struct Shared {
    adapter: OnceLock<super::adapter::Adapter>,
    outputs: Mutex<Vec<(app::AppSrc, bool)>>,
    cuda: OnceLock<gst::Context>,
    vulkan: OnceLock<vulkan::Device>,
    snapshot: Mutex<Snapshot>,
    fresh: Condvar,
}

#[derive(Default)]
struct Snapshot {
    requested: bool,
    sample: Option<(Instant, gst::Sample)>,
}

impl Frames {
    pub(super) fn select_adapter(&self, node: &str) -> &super::adapter::Adapter {
        self.0
            .adapter
            .get_or_init(|| super::adapter::Adapter::detect(node))
    }

    pub(crate) fn adapter(&self) -> &super::adapter::Adapter {
        static SOFTWARE: std::sync::LazyLock<super::adapter::Adapter> =
            std::sync::LazyLock::new(Default::default);
        self.0.adapter.get().unwrap_or(&SOFTWARE)
    }

    pub fn cuda_capture(&self) -> bool {
        self.0.vulkan.get().is_none() && super::compositor::gpu_capture(self.adapter().cuda)
    }

    pub fn vulkan_capture(&self) -> bool {
        self.0.vulkan.get().is_some()
    }

    pub fn capture_name(&self) -> &'static str {
        if self.vulkan_capture() {
            "Vulkan"
        } else if self.cuda_capture() {
            "CUDA"
        } else {
            "CPU"
        }
    }

    pub fn available(&self, codec: Codec) -> bool {
        codec.nv_available(|name| self.adapter().available(name))
            || (codec == Codec::Hevc
                && self.adapter().available("vah265enc")
                && codec.rtp_available(|n| self.adapter().available(n)))
            || self.0.vulkan.get().is_some_and(|v| v.supports(codec))
    }

    pub fn reserve(&self, preference: VideoPreference, size: (u32, u32)) -> Option<Direct> {
        self.0.vulkan.get()?.reserve(preference, size)
    }

    pub(super) fn prepare_vulkan(
        &self,
        source: &gst::Element,
        sink: &app::AppSink,
        options: Vec<vulkan::Encoder>,
        size: (u32, u32),
        fps: u32,
    ) -> Result<()> {
        let (device, mut download) = vulkan::Device::prepare(source, sink, options, size, fps)?;
        // Keep GPU work off the Wayland thread, even with multiple viewers.
        let (tx, rx) = mpsc::sync_channel(1);
        let frames = self.clone();
        std::thread::Builder::new()
            .name("vulkan-frames".into())
            .spawn(move || {
                while let Ok(sample) = rx.recv() {
                    frames.push_vulkan(&sample, &mut download);
                }
            })?;
        self.0
            .vulkan
            .set(device)
            .ok()
            .context("Vulkan already initialized")?;
        Self::listen(sink, move |sample| {
            let _ = tx.try_send(sample);
        });
        Ok(())
    }

    pub fn install(&self, source: &gst::Element, sink: &app::AppSink) {
        let mut query = gst::query::Context::new("gst.cuda.context");
        if let Some(ctx) = source
            .static_pad("src")
            .filter(|pad| pad.query(&mut query))
            .and_then(|_| query.context_owned())
        {
            let _ = self.0.cuda.set(ctx);
        }
        let frames = self.clone();
        Self::listen(sink, move |sample| {
            let outputs = frames.0.outputs.lock().clone();
            for (src, _) in outputs {
                send(&src, &sample, false);
            }
        });
    }

    // appsink/appsrc separates the pipelines, so normal context queries
    // cannot reach the compositor. Bind before NULL → READY.
    pub fn bind(&self, pipeline: &gst::Pipeline, src: &app::AppSrc, direct: bool) -> Result<()> {
        self.adapter().bind(pipeline);
        if direct {
            self.0
                .vulkan
                .get()
                .context("missing Vulkan device")?
                .share(pipeline, src)?;
        } else if let Some(ctx) = self.0.cuda.get() {
            pipeline.set_context(ctx);
        }
        Ok(())
    }

    fn listen(sink: &app::AppSink, forward: impl Fn(gst::Sample) + Send + Sync + 'static) {
        sink.set_callbacks(
            app::AppSinkCallbacks::builder()
                .new_sample(move |sink| {
                    forward(sink.pull_sample().map_err(|_| gst::FlowError::Eos)?);
                    Ok(gst::FlowSuccess::Ok)
                })
                .build(),
        );
    }

    fn push_vulkan(&self, sample: &gst::Sample, download: &mut vulkan::Readback) {
        let outputs = self.0.outputs.lock().clone();
        let wanted = self.0.snapshot.lock().requested;
        if wanted || outputs.iter().any(|(_, native)| !native) {
            let frame = download.read(sample, gst::ClockTime::from_mseconds(250));
            if let Ok(Some(cpu)) = &frame {
                for (src, native) in &outputs {
                    if !native {
                        send(src, cpu, false);
                    }
                }
            }
            if wanted {
                let mut snapshot = self.0.snapshot.lock();
                snapshot.requested = false;
                snapshot.sample = frame
                    .as_ref()
                    .ok()
                    .and_then(|f| f.as_ref())
                    .map(|cpu| (Instant::now(), cpu.clone()));
                self.0.fresh.notify_all();
            }
            if let Err(err) = frame {
                log::warn!("Vulkan frame readback failed: {err}");
                // A timed-out transfer may still be using this image.
                return;
            }
        }
        for (src, native) in outputs {
            if native {
                send(&src, sample, true);
            }
        }
    }

    /// Called only on blocking workers. Nearby requests reuse the same download.
    pub fn snapshot(&self) -> Option<gst::Sample> {
        let mut latest = self.0.snapshot.lock();
        if let Some((at, sample)) = &latest.sample {
            if at.elapsed() < Duration::from_millis(32) {
                return Some(sample.clone());
            }
        }
        latest.requested = true;
        self.0
            .fresh
            .wait_while_for(&mut latest, |s| s.requested, Duration::from_millis(320));
        if latest.requested {
            return None;
        }
        latest.sample.as_ref().map(|(_, sample)| sample.clone())
    }

    pub fn attach(&self, src: app::AppSrc, direct: Option<Direct>) -> Subscription {
        self.0.outputs.lock().push((src.clone(), direct.is_some()));
        Subscription {
            frames: self.clone(),
            src,
            _direct: direct,
        }
    }
}

fn send(src: &app::AppSrc, sample: &gst::Sample, native: bool) {
    let Some(buffer) = sample.buffer() else {
        return;
    };
    if let Some(caps) = sample.caps() {
        if src.caps().as_deref() != Some(caps) {
            src.set_caps(Some(&caps.to_owned()));
        }
    }
    // Each appsrc timestamps against its own clock. Share pixel memory only.
    let mut frame = buffer.copy();
    let header = frame.make_mut();
    if native {
        // The compositor recycles a Vulkan ring slot when the producer's
        // buffer is released, not when our independent header goes away.
        gst::ParentBufferMeta::add(header, &buffer.to_owned());
    }
    header.set_pts(None);
    header.set_dts(None);
    let _ = src.push_buffer(frame);
}

pub struct Subscription {
    frames: Frames,
    src: app::AppSrc,
    _direct: Option<Direct>,
}
impl Drop for Subscription {
    fn drop(&mut self) {
        self.frames
            .0
            .outputs
            .lock()
            .retain(|(src, _)| *src != self.src);
    }
}
