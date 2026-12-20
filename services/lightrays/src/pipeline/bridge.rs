//! One compositor sink, independently paced encoders. A slow or disconnected
//! receiver must never stall the compositor or steal frames from another peer.
use gst::prelude::*;
use gstreamer as gst;
use gstreamer_app as app;
use parking_lot::Mutex;
use std::sync::Arc;

#[derive(Clone, Default)]
pub struct Frames(
    Arc<Mutex<Vec<app::AppSrc>>>,
    Arc<Mutex<Option<gst::Context>>>,
);

impl Frames {
    // appsink/appsrc separates the pipelines, so normal context queries
    // cannot reach the compositor. NVENC needs the very same CUDA context.
    pub fn bind_cuda_context(&self, source: &gst::Element) {
        let mut query = gst::query::Context::new("gst.cuda.context");
        let ctx = source
            .static_pad("src")
            .filter(|pad| pad.query(&mut query))
            .and_then(|_| query.context_owned());
        *self.1.lock() = ctx;
    }

    pub fn apply_cuda_context(&self, pipeline: &gst::Pipeline) {
        if let Some(ctx) = self.1.lock().clone() {
            pipeline.set_context(&ctx);
            log::info!("Shared compositor CUDA context with encoder");
        }
    }

    pub fn install(&self, sink: &app::AppSink) {
        let frames = self.clone();
        sink.set_callbacks(
            app::AppSinkCallbacks::builder()
                .new_sample(move |sink| {
                    let sample = sink.pull_sample().map_err(|_| gst::FlowError::Eos)?;
                    frames.push(&sample);
                    Ok(gst::FlowSuccess::Ok)
                })
                .build(),
        );
    }

    fn push(&self, sample: &gst::Sample) {
        let Some(buffer) = sample.buffer() else {
            return;
        };
        let outputs = self.0.lock().clone();
        for src in outputs {
            if let Some(caps) = sample.caps() {
                if src.caps().as_deref() != Some(caps) {
                    src.set_caps(Some(&caps.to_owned()));
                }
            }
            // Each appsrc timestamps against its own clock. Share pixel memory only.
            let mut frame = buffer.copy();
            let header = frame.make_mut();
            header.set_pts(None);
            header.set_dts(None);
            let _ = src.push_buffer(frame);
        }
    }

    pub fn attach(&self, src: app::AppSrc) -> Subscription {
        self.0.lock().push(src.clone());
        Subscription(self.clone(), src)
    }
}

pub struct Subscription(Frames, app::AppSrc);
impl Drop for Subscription {
    fn drop(&mut self) {
        self.0 .0.lock().retain(|src| *src != self.1);
    }
}
