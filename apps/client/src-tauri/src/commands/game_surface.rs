//! Present GStreamer frames on the same underlay as movie playback. GTK owns
//! the parent and all input. Only this worker accesses the child's GL context.
pub(crate) mod monitors;
use super::game::PictureLayout;
use crate::render::{VideoSurface, WindowHandles};
use glow::{HasContext, PixelUnpackData};
use tauri::Manager;

pub(super) fn parent(app: &tauri::AppHandle) -> Result<WindowHandles, String> {
    let win = app.get_webview_window("main").ok_or("Hauptfenster fehlt")?;
    let (tx, rx) = std::sync::mpsc::sync_channel(1);
    app.run_on_main_thread(move || {
        let _ = tx.send((|| {
            use gtk::prelude::WidgetExt;
            let gtk = win.gtk_window().map_err(|e| e.to_string())?;
            if !gtk.is_mapped() {
                return Err("Fenster nicht sichtbar".into());
            }
            crate::render::read_handles(
                &win,
                (gtk.allocated_width() as u32, gtk.allocated_height() as u32),
            )
        })());
    })
    .map_err(|e| e.to_string())?;
    rx.recv_timeout(std::time::Duration::from_secs(3))
        .map_err(|e| e.to_string())?
}

pub(super) struct GameSurface {
    gl: glow::Context,
    program: glow::Program,
    textures: [glow::Texture; 4],
    sizes: [(i32, i32); 4],
    packed: bool,
    pub pip: bool,
    pub probe: std::cell::RefCell<super::game_monitor::Probe>,
    pub dma: Option<super::game_dma::Import>,
    pub pointer: Option<super::game_pointer::GamePointer>,
    canvas: VideoSurface,
}

fn fit([x, y, w, h]: [f32; 4], size: [u32; 2], video: [u32; 2]) -> [i32; 4] {
    let [sw, sh] = size.map(|n| n as f32);
    let [iw, ih] = video.map(|n| n as f32);
    let scale = (sw * w / iw).min(sh * h / ih);
    let (a, b) = (iw * scale, ih * scale);
    [
        (x + w * 0.5) * sw - a * 0.5,
        (1. - y - h * 0.5) * sh - b * 0.5,
        a,
        b,
    ]
    .map(|n| n.round() as i32)
}

#[test]
fn couch_fit_preserves_the_video_shape_and_converts_top_left_coordinates() {
    assert_eq!(
        fit([0., 0., 0.5, 1.], [5120, 1440], [1280, 720]),
        [0, 0, 2560, 1440]
    );
    assert_eq!(
        fit([0., 0., 1., 0.5], [1920, 1080], [1280, 720]),
        [480, 540, 960, 540]
    );
    assert_eq!(
        fit([0., 0., 1., 1.], [1440, 900], [1280, 720]),
        [0, 45, 1440, 810]
    );
}

impl GameSurface {
    pub fn new(parent: WindowHandles, packed: bool, linear: bool) -> Result<Self, String> {
        // SDL's accelerated fallback can leave GLX current on this worker.
        // EGL rejects that with BAD_ACCESS. SDL restores its renderer lazily
        // if we need the separate-window fallback.
        // SAFETY: only detach the current thread's own SDL GL context.
        unsafe {
            if !sdl2::sys::SDL_GL_GetCurrentContext().is_null()
                && sdl2::sys::SDL_GL_MakeCurrent(std::ptr::null_mut(), std::ptr::null_mut()) != 0
            {
                return Err(sdl2::get_error());
            }
        }
        let bound = crate::render::wl::bind(&parent)?;
        let pointer = super::game_pointer::GamePointer::new(&bound)
            .map_err(|e| log::warn!("Mausfang: {e}"))
            .ok();
        let canvas = VideoSurface::from_bound(&parent, (parent.width, parent.height), bound)?;
        let gl = canvas.graphics();
        // SAFETY: all GL names below belong to canvas, which stays current
        // until its destructor releases the context and its resources.
        unsafe {
            let program = gl.create_program()?;
            for (stage, source) in [
                (
                    glow::VERTEX_SHADER,
                    r#"attribute vec2 pos; varying vec2 uv;
                void main(){ uv=vec2(pos.x,-pos.y)*0.5+0.5;gl_Position=vec4(pos,0.,1.); }"#,
                ),
                (
                    glow::FRAGMENT_SHADER,
                    r#"precision mediump float;
                varying vec2 uv;
                uniform sampler2D luma,cb,cr,picture;
                uniform int mode;
                void main(){
                    if(mode==2){gl_FragColor=vec4(texture2D(picture,uv).bgr,1.);return;}
                    vec4 y=texture2D(luma,uv);
                    if(mode==1){gl_FragColor=vec4(y.bgr,1.);return;}
                    float u=texture2D(cb,uv).r-0.50196;
                    float v=texture2D(cr,uv).r-0.50196;
                    gl_FragColor=vec4(vec3(1.16438*(y.r-0.062745))+vec3(1.79274*v,-0.21325*u-0.53291*v,2.11240*u),1.);
                }"#,
                ),
            ] {
                let shader = gl.create_shader(stage)?;
                gl.shader_source(shader, source);
                gl.compile_shader(shader);
                if !gl.get_shader_compile_status(shader) {
                    return Err(gl.get_shader_info_log(shader));
                }
                gl.attach_shader(program, shader);
                gl.delete_shader(shader);
            }
            gl.bind_attrib_location(program, 0, "pos");
            gl.link_program(program);
            if !gl.get_program_link_status(program) {
                return Err(gl.get_program_info_log(program));
            }
            gl.use_program(Some(program));
            gl.bind_buffer(glow::ARRAY_BUFFER, Some(gl.create_buffer()?));
            let vertices = [-1i8, -1, 1, -1, -1, 1, 1, 1].map(|v| v as u8);
            gl.buffer_data_u8_slice(glow::ARRAY_BUFFER, &vertices, glow::STATIC_DRAW);
            gl.enable_vertex_attrib_array(0);
            gl.vertex_attrib_pointer_f32(0, 2, glow::BYTE, false, 0, 0);
            gl.pixel_store_i32(glow::UNPACK_ALIGNMENT, 1);
            let textures = [
                gl.create_texture()?,
                gl.create_texture()?,
                gl.create_texture()?,
                gl.create_texture()?,
            ];
            for (i, key) in ["luma", "cb", "cr", "picture"].iter().enumerate() {
                gl.uniform_1_i32(gl.get_uniform_location(program, key).as_ref(), i as i32);
                gl.active_texture(glow::TEXTURE0 + i as u32);
                gl.bind_texture(glow::TEXTURE_2D, Some(textures[i]));
                for param in [glow::TEXTURE_MIN_FILTER, glow::TEXTURE_MAG_FILTER] {
                    gl.tex_parameter_i32(
                        glow::TEXTURE_2D,
                        param,
                        if linear || i != 0 {
                            glow::LINEAR
                        } else {
                            glow::NEAREST
                        } as i32,
                    );
                }
                for param in [glow::TEXTURE_WRAP_S, glow::TEXTURE_WRAP_T] {
                    gl.tex_parameter_i32(glow::TEXTURE_2D, param, glow::CLAMP_TO_EDGE as i32);
                }
            }
            let dma = if !packed && std::env::var_os("STREAMARR_DISABLE_DMABUF").is_none() {
                super::game_dma::Import::new(&canvas, &gl)
            } else {
                None
            };
            Ok(Self {
                probe: Default::default(),
                dma,
                gl,
                program,
                textures,
                sizes: [(0, 0); 4],
                packed,
                pip: false,
                pointer,
                canvas,
            })
        }
    }

    pub fn import_frame(&mut self, sample: &gstreamer::Sample) -> Option<(u32, u32)> {
        let size = self.dma.as_mut()?.load(&self.gl, sample)?;
        self.sizes[0] = (size.0 as i32, size.1 as i32);
        Some(size)
    }
    pub fn upload(
        &mut self,
        slot: usize,
        w: u32,
        h: u32,
        pitch: i32,
        bytes: &[u8],
    ) -> Result<(), String> {
        if slot == 0 && self.dma.as_mut().is_some_and(|d| d.clear()) {
            self.sizes[0] = (0, 0);
        }
        let rgb = slot == 3 || self.packed;
        let row = w as usize * if rgb { 4 } else { 1 };
        if pitch < 0
            || (pitch as usize) < row
            || bytes.len() < (h as usize - 1) * pitch as usize + row
        {
            return Err("Ungültige Bildzeile".into());
        }
        let contiguous;
        let data = if pitch as usize == row {
            bytes
        } else {
            contiguous = bytes
                .chunks(pitch as usize)
                .take(h as usize)
                .flat_map(|line| line[..row].iter().copied())
                .collect::<Vec<_>>();
            &contiguous
        };
        let size = (w as i32, h as i32);
        let format = if rgb { glow::RGBA } else { glow::LUMINANCE };
        // SAFETY: size, byte count and row stride have been checked above.
        unsafe {
            let gl = &self.gl;
            gl.active_texture(glow::TEXTURE0 + slot as u32);
            gl.bind_texture(glow::TEXTURE_2D, Some(self.textures[slot]));
            let pixels = PixelUnpackData::Slice(Some(data));
            if self.sizes[slot] != size {
                gl.tex_image_2d(
                    glow::TEXTURE_2D,
                    0,
                    format as i32,
                    size.0,
                    size.1,
                    0,
                    format,
                    glow::UNSIGNED_BYTE,
                    pixels,
                );
                self.sizes[slot] = size;
            } else {
                gl.tex_sub_image_2d(
                    glow::TEXTURE_2D,
                    0,
                    0,
                    0,
                    size.0,
                    size.1,
                    format,
                    glow::UNSIGNED_BYTE,
                    pixels,
                );
            }
        }
        Ok(())
    }

    pub fn upload_frame(
        &mut self,
        frame: &gstreamer_video::VideoFrameRef<&gstreamer::BufferRef>,
    ) -> Result<(), String> {
        use gstreamer_video::prelude::*;
        let (w, h) = (frame.width(), frame.height());
        for i in 0..if self.packed { 1 } else { 3 } {
            let (pw, ph) = if i == 0 {
                (w, h)
            } else {
                (w.div_ceil(2), h.div_ceil(2))
            };
            self.upload(
                i,
                pw,
                ph,
                frame.plane_stride()[i],
                frame.plane_data(i as u32).map_err(|e| e.to_string())?,
            )?;
        }
        Ok(())
    }

    /// The caller supplies normalized top-left rectangles. Draw in one pass
    /// into the same opaque video layer used by the single game player.
    pub fn draw_grid<'a>(
        &mut self,
        size: [u32; 2],
        tiles: impl Iterator<Item = ([f32; 4], &'a gstreamer::Sample)>,
    ) -> Result<(), String> {
        self.canvas.activate()?;
        if self.canvas.size() != (size[0] as i32, size[1] as i32) {
            self.canvas.resize((size[0], size[1]))?;
        }
        let gl = &self.gl;
        // SAFETY: this worker owns the active EGL context and shader.
        unsafe {
            gl.clear_color(0., 0., 0., 1.);
            gl.clear(glow::COLOR_BUFFER_BIT);
            gl.uniform_1_i32(gl.get_uniform_location(self.program, "mode").as_ref(), 0);
        }
        for (rect, sample) in tiles {
            let info =
                gstreamer_video::VideoInfo::from_caps(sample.caps().ok_or("Videoformat fehlt")?)
                    .map_err(|e| e.to_string())?;
            if info.format() != gstreamer_video::VideoFormat::I420 {
                return Err("Kein I420-Spielbild".into());
            }
            let frame = gstreamer_video::VideoFrameRef::from_buffer_ref_readable(
                sample.buffer().ok_or("Bild fehlt")?,
                &info,
            )
            .map_err(|e| e.to_string())?;
            let [x, y, w, h] = fit(rect, size, [info.width(), info.height()]);
            if w <= 0 || h <= 0 {
                continue;
            }
            self.upload_frame(&frame)?;
            // SAFETY: validated rectangle, same four vertices as paint().
            unsafe {
                self.gl.viewport(x, y, w, h);
                self.gl.draw_arrays(glow::TRIANGLE_STRIP, 0, 4);
            }
        }
        self.canvas.present()
    }

    pub fn picture(&mut self, (w, h): (u32, u32), bytes: &[u8]) -> Result<(), String> {
        self.upload(3, w, h, (w * 4) as i32, bytes)?;
        self.pip = true;
        Ok(())
    }

    pub fn draw(
        &mut self,
        layout: PictureLayout,
        size: [u32; 2],
        new_frame: bool,
    ) -> Result<(), String> {
        if self.sizes[0].0 == 0 {
            return Ok(());
        }
        if size[0] > 0 && size[1] > 0 && self.canvas.size() != (size[0] as i32, size[1] as i32) {
            self.canvas.resize((size[0], size[1]))?;
        }
        self.paint(layout, new_frame);
        self.canvas.present()
    }

    fn paint(&self, layout: PictureLayout, new_frame: bool) {
        let (w, h) = self.canvas.size();
        let (vw, vh) = self.sizes[0];
        let game_width = if layout.split && self.pip { w / 2 } else { w };
        let scale = (game_width as f64 / vw as f64).min(h as f64 / vh as f64);
        let (x, y) = (
            (scale * vw as f64).round() as i32,
            (scale * vh as f64).round() as i32,
        );
        // SAFETY: fixed four-vertex strip, worker-local textures and program.
        unsafe {
            let gl = &self.gl;
            let mode = gl.get_uniform_location(self.program, "mode");
            gl.clear_color(0., 0., 0., 1.);
            gl.uniform_1_i32(mode.as_ref(), self.packed as i32);
            let draw_game = || {
                if !self.dma.as_ref().is_some_and(|d| d.draw(gl, self.program)) {
                    gl.draw_arrays(glow::TRIANGLE_STRIP, 0, 4);
                }
            };
            // Downsample the entire game so a stationary crosshair cannot hide motion.
            // Overwrite the test viewport before presentation. Never sample PiP or HUD.
            let mut probe = self.probe.borrow_mut();
            if new_frame && w >= 16 && h >= 9 && probe.active(std::time::Instant::now()) {
                gl.viewport(0, 0, 16, 9);
                draw_game();
                let mut patch = [0; 16 * 9 * 4];
                gl.read_pixels(
                    0,
                    0,
                    16,
                    9,
                    glow::RGBA,
                    glow::UNSIGNED_BYTE,
                    glow::PixelPackData::Slice(Some(&mut patch)),
                );
                probe.frame(std::time::Instant::now(), patch);
            }
            gl.clear(glow::COLOR_BUFFER_BIT);
            gl.viewport((game_width - x) / 2, (h - y) / 2, x, y);
            draw_game();
            if self.pip {
                let r = super::game_window::picture_rect((w as u32, h as u32), layout);
                gl.viewport(r.x(), h - r.bottom(), r.width() as i32, r.height() as i32);
                gl.uniform_1_i32(mode.as_ref(), 2);
                // BGR0 frames carry no alpha. Blend just the video plane, keeping the
                // opaque game output and WebView controls independent of this setting.
                let alpha = layout.opacity.clamp(0., 1.) as f32;
                if alpha < 1. {
                    gl.enable(glow::BLEND);
                    gl.blend_color(0., 0., 0., alpha);
                    gl.blend_func_separate(
                        glow::CONSTANT_ALPHA,
                        glow::ONE_MINUS_CONSTANT_ALPHA,
                        glow::ZERO,
                        glow::ONE,
                    );
                }
                gl.draw_arrays(glow::TRIANGLE_STRIP, 0, 4);
                gl.disable(glow::BLEND);
            }
        }
    }
}

#[test]
#[ignore = "uses the system Wayland compositor with an unmapped test surface"]
fn native_underlay_pixel_test() {
    use wayland_client::{
        globals::registry_queue_init, protocol::wl_compositor::WlCompositor, Connection, Proxy,
    };
    let _screen = super::game_window::Window::new(Default::default()).unwrap();
    let connection = Connection::connect_to_env().unwrap();
    let (globals, queue) = registry_queue_init::<crate::render::wl::State>(&connection).unwrap();
    let compositor: WlCompositor = globals.bind(&queue.handle(), 4..=6, ()).unwrap();
    let parent = compositor.create_surface(&queue.handle(), ());
    let handles = WindowHandles {
        surface: parent.id().as_ptr() as usize,
        display: connection.backend().display_ptr() as usize,
        width: 640,
        height: 360,
    };
    let mut surface = GameSurface::new(handles, false, true).unwrap();
    let (w, h) = (640, 360);
    surface.upload(0, w, h, 640, &vec![235; 640 * 360]).unwrap();
    for i in [1, 2] {
        surface
            .upload(i, w / 2, h / 2, 320, &vec![128; 320 * 180])
            .unwrap();
    }
    surface
        .picture((640, 360), &[0, 0, 255, 255].repeat(640 * 360))
        .unwrap();
    let sample = |gl: &glow::Context, x, y| {
        let mut pixel = [0; 4];
        // SAFETY: the target has exactly one RGBA pixel of storage.
        unsafe {
            gl.read_pixels(
                x,
                y,
                1,
                1,
                glow::RGBA,
                glow::UNSIGNED_BYTE,
                glow::PixelPackData::Slice(Some(&mut pixel)),
            );
        }
        pixel
    };
    let layout = PictureLayout {
        x: 0.,
        y: 0.,
        size: 100.,
        ..Default::default()
    };
    surface.probe.borrow_mut().arm(std::time::Instant::now());
    for _ in 0..6 {
        surface.paint(layout, false);
    }
    assert_eq!(
        surface.probe.borrow().status(std::time::Instant::now()).0,
        1
    );
    for i in 0..6 {
        surface.pip = i % 2 == 1;
        surface.paint(layout, true);
    }
    assert_eq!(
        surface.probe.borrow().status(std::time::Instant::now()).0,
        2
    );
    surface.probe.borrow_mut().input(std::time::Instant::now());
    surface.upload(0, w, h, 640, &vec![16; 640 * 360]).unwrap();
    surface.paint(layout, true);
    surface.paint(layout, false);
    assert!(surface
        .probe
        .borrow()
        .status(std::time::Instant::now())
        .1
        .is_none());
    surface.paint(layout, true);
    assert!(surface
        .probe
        .borrow()
        .status(std::time::Instant::now())
        .1
        .is_some());
    surface.upload(0, w, h, 640, &vec![235; 640 * 360]).unwrap();
    surface.paint(layout, true);
    let game = sample(&surface.gl, 320, 180);
    let pip = sample(&surface.gl, 20, 340);
    assert!(game[..3].iter().all(|c| *c > 245), "{game:?}");
    assert!(pip[0] > 245 && pip[1] < 10 && pip[2] < 10, "{pip:?}");
    surface.paint(
        PictureLayout {
            opacity: 0.5,
            ..layout
        },
        false,
    );
    let mixed = sample(&surface.gl, 20, 340);
    assert!(
        mixed[0] > 245 && (120..=135).contains(&mixed[1]) && (120..=135).contains(&mixed[2]),
        "{mixed:?}"
    );
    assert_eq!(sample(&surface.gl, 320, 180), game);
    let split = PictureLayout {
        split: true,
        ..layout
    };
    surface.canvas.resize((5120, 1440)).unwrap();
    surface.canvas.present().unwrap();
    surface
        .picture((2560, 1440), &[0, 0, 255, 255].repeat(2560 * 1440))
        .unwrap();
    surface.paint(split, false);
    assert_eq!(sample(&surface.gl, 2559, 720), game);
    assert_eq!(sample(&surface.gl, 2560, 720), pip);
    assert_eq!(sample(&surface.gl, 5119, 1439), pip);
    surface.pip = false;
    surface.paint(split, false);
    assert_eq!(sample(&surface.gl, 3200, 720), game);
    surface.canvas.resize((640, 360)).unwrap();
    surface.canvas.present().unwrap();
    surface.paint(layout, true);
    assert_eq!(sample(&surface.gl, 20, 340), game);
    surface.draw(layout, [800, 450], true).unwrap();
    assert_eq!(unsafe { surface.gl.get_error() }, glow::NO_ERROR);
    if std::env::var_os("STREAMARR_TEST_DMABUF").is_some() {
        use gstreamer as gst;
        gst::init().unwrap();
        assert!(surface.dma.is_some(), "no external texture support");
        let pipeline=gst::parse::launch("videotestsrc num-buffers=4 pattern=red ! video/x-raw,format=NV12,width=5120,height=1440 ! vah265enc ! h265parse ! vah265dec ! videoconvert ! appsink name=screen sync=false").unwrap().downcast::<gst::Pipeline>().unwrap();
        let sink = pipeline
            .by_name("screen")
            .unwrap()
            .downcast::<gstreamer_app::AppSink>()
            .unwrap();
        super::game_dma::negotiate(&sink);
        pipeline.set_state(gst::State::Playing).unwrap();
        let image = sink.try_pull_sample(gst::ClockTime::from_seconds(4));
        let image = image.expect("VA sample");
        eprintln!("DMA sample {:?}", image.caps());
        assert_eq!(surface.import_frame(&image), Some((5120, 1440)));
        surface.paint(layout, true);
        let red = sample(&surface.gl, 320, 180);
        assert!(red[0] > 210 && red[1] < 50 && red[2] < 50, "{red:?}");
        pipeline.set_state(gst::State::Null).unwrap();
        for (color, mode) in [
            (
                "bt2100-pq",
                streamarr_desktop_player::toolbar::GameColor::Pq,
            ),
            (
                "bt2100-hlg",
                streamarr_desktop_player::toolbar::GameColor::Hlg,
            ),
        ] {
            let hdr=gst::parse::launch(&format!("videotestsrc num-buffers=3 pattern=white ! video/x-raw,format=P010_10LE,colorimetry={color},width=5120,height=1440 ! vah265enc ! h265parse ! vah265dec ! videoconvert ! appsink name=screen sync=false")).unwrap().downcast::<gst::Pipeline>().unwrap();
            let out = hdr
                .by_name("screen")
                .unwrap()
                .downcast::<gstreamer_app::AppSink>()
                .unwrap();
            super::game_dma::negotiate(&out);
            hdr.set_state(gst::State::Playing).unwrap();
            let sample10 = out.try_pull_sample(gst::ClockTime::from_seconds(5));
            hdr.set_state(gst::State::Null).unwrap();
            let image = sample10.expect("HDR sample");
            assert_eq!(
                surface.import_frame(&image),
                Some((5120, 1440)),
                "{:?}",
                image.caps()
            );
            assert_eq!(
                surface.dma.as_ref().unwrap().format,
                mode,
                "{:?}",
                image.caps()
            );
            surface.paint(layout, true);
            let white = sample(&surface.gl, 320, 180);
            assert!(white[..3].iter().all(|c| *c > 210), "{mode:?} {white:?}");
        }
        // Drivers can pin DMA memory for a decoder's lifetime. A fresh
        // receiver negotiates system memory rather than mutating a live pool.
        let cpu=gst::parse::launch("videotestsrc num-buffers=4 pattern=red ! video/x-raw,format=NV12,width=5120,height=1440 ! vah265enc ! h265parse ! vah265dec ! videoconvert ! video/x-raw,format=I420 ! appsink name=screen sync=false").unwrap().downcast::<gst::Pipeline>().unwrap();
        let fallback = cpu
            .by_name("screen")
            .unwrap()
            .downcast::<gstreamer_app::AppSink>()
            .unwrap();
        cpu.set_state(gst::State::Playing).unwrap();
        let frame = fallback.try_pull_sample(gst::ClockTime::from_seconds(4));
        cpu.set_state(gst::State::Null).unwrap();
        let frame = frame.unwrap();
        use gstreamer_video::prelude::*;
        let info = gstreamer_video::VideoInfo::from_caps(frame.caps().unwrap()).unwrap();
        let cpu_frame = gstreamer_video::VideoFrameRef::from_buffer_ref_readable(
            frame.buffer().unwrap(),
            &info,
        )
        .unwrap();
        for i in 0..3 {
            let scale = if i == 0 { 1 } else { 2 };
            surface
                .upload(
                    i,
                    5120 / scale,
                    1440 / scale,
                    cpu_frame.plane_stride()[i],
                    cpu_frame.plane_data(i as u32).unwrap(),
                )
                .unwrap();
        }
        surface.paint(layout, true);
        let red = sample(&surface.gl, 320, 180);
        assert!(red[0] > 210 && red[1] < 50 && red[2] < 50, "{red:?}");
    }
    drop(surface);
    parent.destroy();
}
