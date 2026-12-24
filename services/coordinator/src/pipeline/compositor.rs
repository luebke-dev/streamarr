//! Headless Wayland compositor startup.
//!
//! Wraps `waylanddisplaysrc` + a capsfilter + an `appsink` into a GStreamer
//! pipeline and waits up to five seconds for the wayland-server thread to
//! post its `WAYLAND_DISPLAY` application message. Returns the freshly
//! built [`Compositor`] handle and the socket name (`wayland-0`, …) so
//! the caller can pass it on to spawned containers.

use crate::stream::Compositor;

use gstreamer as gst;
use gstreamer::prelude::*;
use gstreamer_app as gst_app;

use std::os::unix::fs::PermissionsExt;

/// Remove abandoned Wayland sockets while preserving live sessions and Sway IPC.
pub fn cleanup_stale_sockets(xdg_runtime_dir: &str) {
    let dir = match std::fs::read_dir(xdg_runtime_dir) {
        Ok(d) => d,
        Err(_) => return,
    };
    for entry in dir.flatten() {
        let name = entry.file_name();
        let name = name.to_string_lossy();
        // Only reap `wayland-*`: waylanddisplaysrc refuses to bind a socket
        // name that already exists, so a crashed session's leftover must go.
        // Do NOT touch `sway-ipc.<uid>.<pid>.sock`: those names are pid-unique
        // (a new sway never needs to reclaim them) and the runtime dir is
        // shared, so reaping them would wipe the LIVE IPC socket of another
        // running sway session — breaking its resize/control channel.
        if !name.starts_with("wayland-") {
            continue;
        }
        // Skip a wayland socket that still has a live listener — another
        // running session owns it (waylanddisplaysrc just picks the next free
        // wayland-N), and reaping it or its `.lock` would break that session's
        // compositor. Only truly dead (crashed) sockets are removed.
        let socket_name = name.trim_end_matches(".lock");
        let socket_path = format!("{}/{}", xdg_runtime_dir.trim_end_matches('/'), socket_name);
        if std::os::unix::net::UnixStream::connect(&socket_path).is_ok() {
            continue;
        }
        if let Err(e) = std::fs::remove_file(entry.path()) {
            log::debug!("Failed to remove stale socket {}: {}", name, e);
        } else {
            log::debug!("Removed stale socket: {}", name);
        }
    }
}

fn cuda_device(ordinal: Option<u32>) -> Option<u32> {
    let id = std::env::var("COORDINATOR_CUDA_DEVICE")
        .ok()?
        .parse::<u32>()
        .ok()?;
    if Some(id) != ordinal {
        return None;
    }
    static AVAILABLE: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    (*AVAILABLE.get_or_init(|| {
        gst::ElementFactory::find("waylanddisplaysrc").is_some_and(|factory| {
            factory.static_pad_templates().iter().any(|pad| {
                let caps = pad.caps();
                (0..caps.size()).any(|i| {
                    caps.features(i)
                        .is_some_and(|f| f.contains("memory:CUDAMemory"))
                })
            })
        })
    }))
    .then_some(id)
}

pub fn gpu_capture(ordinal: Option<u32>) -> bool {
    if ordinal.is_none() {
        return false;
    }
    let available = |name: &str| gst::ElementFactory::find(name).is_some();
    available("cudaconvertscale")
        && available("cudadownload")
        && (cuda_device(ordinal).is_some()
            || (std::env::var("COORDINATOR_DMABUF").as_deref() == Ok("1")
                && available("glupload")
                && available("glcolorconvert")
                && available("cudaupload")))
}

pub(super) fn nv12_available(memory: &'static str) -> bool {
    gst::ElementFactory::find("waylanddisplaysrc").is_some_and(|factory| {
        let caps = gst::Caps::builder("video/x-raw")
            .features([memory])
            .field("format", "NV12")
            .build();
        factory
            .static_pad_templates()
            .iter()
            .any(|pad| pad.caps().can_intersect(&caps))
    })
}

/// Probe before launching the game. A failed Vulkan attempt must release
/// the display and all GPU resources before retrying the usual path.
pub fn start(
    xdg: &str,
    node: &str,
    size: (u32, u32),
    fps: u32,
    prefer_vulkan: bool,
    frames: &super::bridge::Frames,
) -> anyhow::Result<(Compositor, String)> {
    let adapter = frames.select_adapter(node);
    let run = |options: Vec<super::vulkan::Encoder>| {
        let vulkan = !options.is_empty();
        let (compositor, display) = launch(xdg, node, size.0, size.1, fps, vulkan, adapter)?;
        let prepare = || -> anyhow::Result<()> {
            let source = compositor
                .element
                .as_ref()
                .ok_or_else(|| anyhow::anyhow!("missing compositor source"))?;
            let sink = compositor
                .sink
                .as_ref()
                .ok_or_else(|| anyhow::anyhow!("missing compositor sink"))?;
            if vulkan {
                frames.prepare_vulkan(source, sink, options, size, fps)?;
            } else {
                frames.install(source, sink);
            }
            Ok(())
        };
        if let Err(err) = prepare() {
            let _ = compositor.pipeline.set_state(gst::State::Null);
            return Err(err);
        }
        Ok((compositor, display))
    };
    if prefer_vulkan {
        let options = if size.0.is_multiple_of(2)
            && size.1.is_multiple_of(2)
            && std::path::Path::new(node).exists()
        {
            super::vulkan::candidates(node)
        } else {
            vec![]
        };
        if options.is_empty() {
            log::info!(
                "No compatible Vulkan Video path for {node} at {size:?}, using default capture"
            );
        } else {
            match run(options) {
                Ok(session) => return Ok(session),
                Err(err) => log::warn!("Vulkan startup failed, retrying default capture: {err:#}"),
            }
        }
    }
    run(vec![])
}

fn launch(
    xdg_runtime_dir: &str,
    render_node: &str,
    width: u32,
    height: u32,
    fps: u32,
    vulkan: bool,
    adapter: &super::adapter::Adapter,
) -> anyhow::Result<(Compositor, String)> {
    let ordinal = adapter.cuda;
    std::fs::create_dir_all(xdg_runtime_dir).ok();
    cleanup_stale_sockets(xdg_runtime_dir);

    let render_node = if std::path::Path::new(render_node).exists() {
        render_node.to_string()
    } else {
        log::info!("No GPU render node, using software rendering");
        "software".to_string()
    };

    let cuda = if vulkan {
        None
    } else {
        cuda_device(ordinal).filter(|_| gpu_capture(ordinal))
    };
    let device = if vulkan {
        "vulkan=true".into()
    } else {
        cuda.map(|id| format!("cuda-device-id={id}"))
            .unwrap_or_default()
    };
    let (kind, upload) = if vulkan {
        ("video/x-raw(memory:VulkanImage),format=NV12", "")
    } else if let Some(id) = cuda {
        log::info!("Native CUDA capture on device {id}");
        let nv12 = std::env::var("COORDINATOR_CUDA_NV12").as_deref() == Ok("1")
            && width.is_multiple_of(2)
            && height.is_multiple_of(2)
            && nv12_available("memory:CUDAMemory");
        if nv12 {
            ("video/x-raw(memory:CUDAMemory),format=NV12,colorimetry=bt709,interlace-mode=progressive,pixel-aspect-ratio=1/1", "")
        } else {
            ("video/x-raw(memory:CUDAMemory),format=BGRA", "")
        }
    } else if gpu_capture(ordinal) {
        // Force GL to render into a regular texture before CUDA import.
        // Passing through the external AB24 texture yields corrupt frames on NVIDIA.
        log::info!("DMA-BUF capture via EGL and CUDA");
        ("video/x-raw(memory:DMABuf),format=DMA_DRM","! glupload ! glcolorconvert ! video/x-raw(memory:GLMemory),format=BGRA ! cudaupload ! video/x-raw(memory:CUDAMemory),format=BGRA")
    } else {
        ("video/x-raw", "")
    };
    let pipeline_str = format!(
        "waylanddisplaysrc render_node={render_node} {device} name=wolf_wl_src \
         ! capsfilter name=res_filter \
           caps=\"{kind},width={width},height={height},framerate={fps}/1\" {upload} \
         ! appsink name=compositor_sink emit-signals=false \
           sync=false max-buffers=2 drop=true"
    );

    log::info!(
        "Compositor pipeline: {}x{}@{}fps render_node={}",
        width,
        height,
        fps,
        render_node
    );

    let pipeline = gst::parse::launch(&pipeline_str)?;
    let pipeline = pipeline
        .downcast::<gst::Pipeline>()
        .map_err(|_| anyhow::anyhow!("Not a Pipeline"))?;

    adapter.bind(&pipeline);
    let bus = pipeline
        .bus()
        .ok_or_else(|| anyhow::anyhow!("No bus on compositor pipeline"))?;

    if let Err(error) = pipeline.set_state(gst::State::Playing) {
        let _ = pipeline.set_state(gst::State::Null);
        return Err(error.into());
    }

    // Wait for the WAYLAND_DISPLAY application message (5 s timeout)
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
    while std::time::Instant::now() < deadline {
        let timeout = gst::ClockTime::from_mseconds(100);
        if let Some(msg) = bus.timed_pop(timeout) {
            match msg.view() {
                gst::MessageView::Application(app) => {
                    if let Some(s) = app.structure() {
                        if s.name().as_str() == "wayland.src" {
                            if let Ok(display) = s.get::<String>("WAYLAND_DISPLAY") {
                                log::info!("Wayland compositor ready: {}", display);

                                // 0o770: owner + group access (no world-writable);
                                // app containers join the same group via UID/GID
                                // remap and connect through the socket.
                                let socket_path = format!("{}/{}", xdg_runtime_dir, display);
                                let lock_path = format!("{}.lock", socket_path);
                                let _ = std::fs::set_permissions(
                                    &socket_path,
                                    std::fs::Permissions::from_mode(0o770),
                                );
                                let _ = std::fs::set_permissions(
                                    &lock_path,
                                    std::fs::Permissions::from_mode(0o660),
                                );

                                let element = pipeline.by_name("wolf_wl_src");
                                let capsfilter = pipeline.by_name("res_filter");
                                let sink = pipeline
                                    .by_name("compositor_sink")
                                    .and_then(|el| el.downcast::<gst_app::AppSink>().ok());

                                let compositor = Compositor {
                                    pipeline,
                                    element,
                                    capsfilter,
                                    sink,
                                    wayland_display: display.clone(),
                                };
                                return Ok((compositor, display));
                            }
                        }
                    }
                }
                gst::MessageView::Error(e) => {
                    let _ = pipeline.set_state(gst::State::Null);
                    anyhow::bail!("waylanddisplaysrc error: {}", e.error());
                }
                _ => {}
            }
        }
    }

    let _ = pipeline.set_state(gst::State::Null);
    anyhow::bail!("waylanddisplaysrc did not post WAYLAND_DISPLAY within 5s")
}
