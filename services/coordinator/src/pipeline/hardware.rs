//! Opt-in end-to-end check for an isolated runner container, without a game,
//! user session or network. Never point it at an existing Wayland display.
use super::timing::Timing;
use super::{bridge::Subscription, video::Plan};
use crate::{
    pipeline::encoder::{Codec, VideoPreference},
    stream::StreamSession,
};
use gst::prelude::*;
use gstreamer as gst;
use gstreamer_app as app;
use parking_lot::Mutex;
use std::{sync::Arc, time::Instant};

struct Playing(gst::Pipeline);
impl Playing {
    fn new(graph: &str) -> Self {
        Self(
            gst::parse::launch(graph)
                .unwrap()
                .downcast::<gst::Pipeline>()
                .unwrap(),
        )
    }
    fn play(&self) {
        self.0.set_state(gst::State::Playing).unwrap();
    }
}
impl Drop for Playing {
    fn drop(&mut self) {
        let _ = self.0.set_state(gst::State::Null);
    }
}

// Keep the test client on the other side of a real Wayland socket.
struct TestClient(std::process::Child);
impl TestClient {
    fn start(display: &str, fps: u32) -> Self {
        Self(
            std::process::Command::new("gst-launch-1.0")
                .env("WAYLAND_DISPLAY", display)
                .args([
                    "-q",
                    "videotestsrc",
                    "is-live=true",
                    "pattern=smpte",
                    "!",
                    &format!("video/x-raw,format=BGRx,width=1280,height=720,framerate={fps}/1"),
                    "!",
                    "waylandsink",
                    "sync=false",
                    "fullscreen=true",
                ])
                .spawn()
                .unwrap(),
        )
    }
}
impl Drop for TestClient {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

// Verify all seven SMPTE bars at their intended positions. The 16:9 video
// must fill the negotiated output (including pillarboxing for ultrawide).
fn assert_bars(sample: &gst::Sample, (w, h): (u32, u32)) {
    let info = gstreamer_video::VideoInfo::from_caps(sample.caps().unwrap()).unwrap();
    assert_eq!((info.width(), info.height()), (w, h));
    let pixels = sample.buffer().unwrap().map_readable().unwrap();
    let picture_w = w.min(h * 16 / 9);
    let picture_h = h.min(w * 9 / 16);
    let left = (w - picture_w) / 2;
    let top = (h - picture_h) / 2;
    let luma =
        |x: u32, y: u32| pixels.as_slice()[y as usize * info.stride()[0] as usize + x as usize];
    for y in [top + picture_h / 5, top + picture_h * 3 / 5] {
        let bars: [u8; 7] =
            std::array::from_fn(|i| luma(left + (2 * i as u32 + 1) * picture_w / 14, y));
        // Limited-range luma of white, yellow, cyan, green, magenta, red
        // and blue with the GST compositor's BT.601 or CUDA's BT.709 matrix.
        let expected = [
            [235, 210, 169, 144, 106, 81, 41],
            [235, 219, 188, 173, 78, 63, 32],
        ];
        assert!(
            expected.iter().any(|reference| bars
                .iter()
                .zip(reference)
                .all(|(value, target)| value.abs_diff(*target) < 8)),
            "unexpected color bars at row {y}: {bars:?}"
        );
        if left > 4 {
            assert!(
                luma(left / 2, y) < 36 && luma(w - left / 2, y) < 36,
                "missing pillarbox"
            );
        }
    }
}

struct StopSession<'a>(&'a StreamSession);
impl Drop for StopSession<'_> {
    fn drop(&mut self) {
        self.0.stop();
    }
}

struct Receiver {
    pipe: Playing,
    sink: app::AppSink,
    timing: Arc<Mutex<Timing>>,
    _sub: Subscription,
}

impl Receiver {
    fn new(session: &StreamSession, plan: Plan, decode: bool) -> Self {
        let decoder = if decode {
            let (pay, caps) = super::video::packetizer(plan.codec);
            let decoder = if plan.codec == Codec::Av1 {
                "rtpav1depay ! av1parse ! av1dec"
            } else if plan.codec == Codec::Hevc {
                "rtph265depay ! h265parse ! avdec_h265"
            } else {
                "rtph264depay ! h264parse ! avdec_h264"
            };
            format!("{pay} mtu=1200 ! {caps} ! {decoder} !")
        } else {
            String::new()
        };
        let pipe = Playing::new(&format!(
            "appsrc name=input is-live=true do-timestamp=true format=time max-buffers=1 block=false leaky-type=downstream ! \
             queue max-size-buffers=1 max-size-bytes=0 max-size-time=0 leaky=downstream ! {} {decoder} \
             appsink name=output max-buffers=2 sync=false drop=true", plan.fragment));
        let src = pipe
            .0
            .by_name("input")
            .unwrap()
            .downcast::<app::AppSrc>()
            .unwrap();
        let sink = pipe
            .0
            .by_name("output")
            .unwrap()
            .downcast::<app::AppSink>()
            .unwrap();
        session
            .frames
            .bind(&pipe.0, &src, plan.direct.is_some())
            .unwrap();
        let timing = Arc::new(Mutex::new(Timing::default()));
        let encoder =
            super::video::encoder_element(&pipe.0, &plan.encoder_name).expect("encoder present");
        Timing::watch_encoder(&timing, &encoder);
        let capture = timing.clone();
        src.static_pad("src")
            .unwrap()
            .add_probe(gst::PadProbeType::BUFFER, move |_, info| {
                if let Some(buffer) = info.buffer() {
                    capture.lock().capture(buffer);
                }
                gst::PadProbeReturn::Ok
            });
        pipe.play();
        let sub = session.frames.attach(src, plan.direct);
        Self {
            pipe,
            sink,
            timing,
            _sub: sub,
        }
    }
    fn pull(&self) -> gst::Sample {
        self.sink
            .try_pull_sample(gst::ClockTime::from_seconds(3))
            .unwrap_or_else(|| {
                panic!(
                    "expected video, bus error {:?}",
                    self.pipe
                        .0
                        .bus()
                        .unwrap()
                        .pop_filtered(&[gst::MessageType::Error])
                );
            })
    }
}

fn number(key: &str, default: u32) -> u32 {
    std::env::var(key)
        .ok()
        .map_or(default, |s| s.parse().unwrap())
}

// Exercise the real relay graph locally. No credentials, capture device,
// microphone or connection to a streaming service are involved.
fn check_broadcast(session: &StreamSession, xdg: &str) {
    // The local broadcast uses the production Pulse binding. The fixture
    // has no playback clients, so the null sink supplies only silence.
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    let audio = rt
        .block_on(crate::stream::pulse::Audio::start(
            xdg,
            "000000000000feed",
            2,
        ))
        .unwrap();
    let sink = "flvdemux name=demux \
                demux.video ! queue ! h264parse ! appsink name=picture max-buffers=2 drop=true sync=false \
                demux.audio ! queue ! aacparse ! appsink name=sound max-buffers=2 drop=true sync=false";
    let pipe = Playing::new(&crate::stream::broadcast::graph(&session.frames, sink));
    audio.endpoint.bind(&pipe.0).unwrap();
    let frames = pipe
        .0
        .by_name("frames")
        .unwrap()
        .downcast::<app::AppSrc>()
        .unwrap();
    session.frames.bind(&pipe.0, &frames, false).unwrap();
    let _sub = session.frames.attach(frames, None);
    pipe.play();
    for (name, media_type) in [("picture", "video/x-h264"), ("sound", "audio/mpeg")] {
        let sink = pipe
            .0
            .by_name(name)
            .unwrap()
            .downcast::<app::AppSink>()
            .unwrap();
        let sample = sink
            .try_pull_sample(gst::ClockTime::from_seconds(4))
            .unwrap_or_else(|| {
                panic!(
                    "no {name} in broadcast: {:?}",
                    pipe.0
                        .bus()
                        .unwrap()
                        .pop_filtered(&[gst::MessageType::Error])
                )
            });
        let caps = sample.caps().unwrap().structure(0).unwrap();
        assert_eq!(caps.name(), media_type);
        assert!(sample.buffer().unwrap().size() > 0);
        if name == "picture" {
            assert_eq!(caps.get::<i32>("width").unwrap(), 1920);
            assert_eq!(caps.get::<i32>("height").unwrap(), 1080);
        } else {
            assert_eq!(caps.get::<i32>("channels").unwrap(), 2);
            assert_eq!(caps.get::<i32>("mpegversion").unwrap(), 4);
        }
    }
    drop(pipe);
    rt.block_on(audio.stop());
    println!("Verified local H.264 and AAC broadcast using private session audio");
}

#[test]
#[ignore = "requires a disposable runtime directory and a GPU"]
fn synthetic_session() {
    let _ = env_logger::try_init();
    let xdg = std::env::var("XDG_RUNTIME_DIR").unwrap();
    assert!(std::path::Path::new(&xdg).starts_with("/tmp"));
    assert!(std::fs::read_dir(&xdg).unwrap().next().is_none());
    let request = number("TEST_VULKAN", 1) == 1;
    let overlap = number("TEST_OVERLAP", 0) == 1;
    for cycle in 0..number("TEST_CYCLES", 1) {
        println!("Starting session {cycle}");
        check_session(&xdg, request, overlap);
    }
}

fn check_session(xdg: &str, request: bool, overlap: bool) {
    let node = std::env::var("COORDINATOR_RENDER_NODE").unwrap();
    let size = (number("TEST_WIDTH", 1920), number("TEST_HEIGHT", 1080));
    let fps = number("TEST_FPS", 60);
    let vk = request && number("TEST_FALLBACK", 0) == 0;
    // A native Vulkan display may still need a host transfer for this codec.
    let direct = vk && number("TEST_EXPECT_TRANSFER", 0) == 0;
    let preference = match std::env::var("TEST_CODEC").as_deref() {
        Ok("av1") => VideoPreference::Av1,
        Ok("hevc") => VideoPreference::Hevc,
        _ => VideoPreference::H264,
    };
    let samples = number("TEST_SAMPLES", 0);
    let session = StreamSession::new(xdg.to_owned(), node, size.0, size.1, fps).unwrap();
    let _stop = StopSession(&session);
    let display = session.start_compositor(request).unwrap();
    assert_eq!(session.frames.vulkan_capture(), vk, "unexpected fallback");
    let game = TestClient::start(&display, fps);
    let plan = || Plan::new(&session.frames, preference, size, fps, 24_000, false);
    let video = plan();
    println!("video={} size={size:?} fps={fps}", video.encoder_name);
    assert_eq!(
        video.codec == Codec::Av1,
        preference == VideoPreference::Av1
    );
    assert_eq!(
        video.codec == Codec::Hevc,
        preference == VideoPreference::Hevc
    );
    assert_eq!(video.direct.is_some(), direct);
    if let Ok(expected) = std::env::var("TEST_ENCODER") {
        assert_eq!(video.encoder_name, expected);
    }
    let tunable = video.tunable;
    let primary = Receiver::new(&session, video, samples == 0);
    for _ in 0..fps / 2 {
        primary.pull();
    }
    if samples > 0 {
        primary.timing.lock().report(None);
        let start = Instant::now();
        let mut intervals = Vec::new();
        let mut previous = start;
        let mut bytes = 0;
        for _ in 0..samples {
            bytes += primary.pull().buffer().unwrap().size();
            let now = Instant::now();
            intervals.push((now - previous).as_secs_f64() * 1000.);
            previous = now;
        }
        let seconds = start.elapsed().as_secs_f64();
        intervals.sort_by(f64::total_cmp);
        println!("TIMING {}", primary.timing.lock().report(None));
        println!(
            "RESULT vk={vk} {preference:?} {:.2} fps, p95 {:.2} ms p99 {:.2} ms {:.0} kbps",
            f64::from(samples) / seconds,
            intervals[intervals.len() * 95 / 100],
            intervals[intervals.len() * 99 / 100],
            bytes as f64 * 8. / seconds / 1000.
        );
    } else {
        assert_bars(&primary.pull(), size);
        if tunable {
            let encoder = super::video::tunable_encoder(&primary.pipe.0).unwrap();
            encoder.set_property("bitrate", 12_000_u32);
            assert_eq!(encoder.property::<u32>("bitrate"), 12_000);
        }
        assert!(session.preview(320).is_some_and(|jpeg| jpeg.len() > 1000));
        let secondary = Plan::new(
            &session.frames,
            VideoPreference::H264,
            (640, 360),
            fps,
            4000,
            false,
        );
        assert!(secondary.direct.is_none());
        let second = Receiver::new(&session, secondary, true);
        let second_sample = second.pull();
        let second_info =
            gstreamer_video::VideoInfo::from_caps(second_sample.caps().unwrap()).unwrap();
        assert_eq!((second_info.width(), second_info.height()), (640, 360));
        for _ in 0..8 {
            primary.pull();
            second.pull();
        }
        if number("TEST_BROADCAST", 0) == 1 {
            check_broadcast(&session, xdg);
        }
        assert_bars(&primary.pull(), size);
        drop(second);
        println!(
            "Decoded non-blank {preference:?}, JPEG preview and a simultaneous 640x360 receiver"
        );
        if overlap {
            // Opening and tearing down another compositor must not invalidate
            // the first one's EGL display. Drain any queued images afterwards.
            check_session(xdg, !request, false);
            for _ in 0..8 {
                primary.pull();
            }
            assert_bars(&primary.pull(), size);
            println!("First compositor still producing frames after the other session ended");
        }
    }
    drop(primary);
    assert_eq!(plan().direct.is_some(), direct);
    drop(game);
    drop(_stop);
    drop(session);

    // The Wayland event loop exits asynchronously. Verify that even the
    // last session releases its private display before the test exits.
    let socket = std::path::Path::new(xdg).join(display);
    let deadline = Instant::now() + std::time::Duration::from_secs(3);
    while socket.try_exists().unwrap() {
        assert!(Instant::now() < deadline, "Wayland display still present");
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
}
