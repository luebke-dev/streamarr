//! VA-API NV12 and P010 surfaces imported directly into the game EGL context.
//! Never map tiled DMA buffers as ordinary CPU-readable pixel rows.
use crate::render::VideoSurface;
use glow::HasContext;
use streamarr_desktop_player::toolbar::GameColor;
use gst::prelude::*;
use gstreamer as gst;
use std::ffi::c_void;
type Handle = *mut c_void;
type Create = unsafe extern "system" fn(Handle, Handle, u32, Handle, *const i32) -> Handle;
type Destroy = unsafe extern "system" fn(Handle, Handle) -> u32;
type Bind = unsafe extern "system" fn(u32, Handle);
const EXTERNAL: u32 = 0x8D65;

pub(super) fn negotiate(sink: &gstreamer_app::AppSink) {
    let pad = sink.static_pad("sink").expect("appsink sink pad");
    pad.add_probe(gst::PadProbeType::QUERY_DOWNSTREAM, |_, info| {
        if let Some(gst::QueryViewMut::Allocation(query)) = info.query_mut().map(|q| q.view_mut()) {
            query.add_allocation_meta::<gstreamer_video::VideoMeta>(None);
            return gst::PadProbeReturn::Handled;
        }
        gst::PadProbeReturn::Ok
    });
    let caps = "video/x-raw(memory:DMABuf),format=DMA_DRM; video/x-raw,format=I420"
        .parse::<gst::Caps>()
        .unwrap();
    sink.set_caps(Some(&caps));
}
pub(super) struct Import {
    display: Handle,
    create: Create,
    destroy: Destroy,
    bind: Bind,
    texture: glow::Texture,
    program: glow::Program,
    // Pin the VA pool entry while it remains available for PiP redraws.
    current: Option<gst::Sample>,
    transfer: i32,
    uniform: glow::UniformLocation,
    pub format: GameColor,
}
impl Import {
    pub fn new(canvas: &VideoSurface, gl: &glow::Context) -> Option<Self> {
        if !gl
            .supported_extensions()
            .contains("GL_OES_EGL_image_external")
        {
            return None;
        }
        let (display, egl) = canvas.game_egl();
        let extensions = egl
            .query_string(Some(display), khronos_egl::EXTENSIONS)
            .ok()?
            .to_str()
            .ok()?;
        if !extensions
            .split_whitespace()
            .any(|e| e == "EGL_EXT_image_dma_buf_import_modifiers")
        {
            return None;
        }
        // SAFETY: resolve the EGL extension signatures on the current display.
        // The GL objects and loader live in the enclosing game surface.
        unsafe {
            let create = std::mem::transmute::<extern "system" fn(), Create>(
                egl.get_proc_address("eglCreateImageKHR")?,
            );
            let destroy = std::mem::transmute::<extern "system" fn(), Destroy>(
                egl.get_proc_address("eglDestroyImageKHR")?,
            );
            let bind = std::mem::transmute::<extern "system" fn(), Bind>(
                egl.get_proc_address("glEGLImageTargetTexture2DOES")?,
            );
            let program = gl.create_program().ok()?;
            for (stage,source) in [
                (glow::VERTEX_SHADER,"attribute vec2 pos; varying vec2 uv; void main(){ uv=vec2(pos.x,-pos.y)*0.5+0.5;gl_Position=vec4(pos,0.,1.);}"),
                (glow::FRAGMENT_SHADER,include_str!("game_video.frag"))
            ] {
                let shader=gl.create_shader(stage).ok()?;
                gl.shader_source(shader,source);gl.compile_shader(shader);
                gl.attach_shader(program,shader);gl.delete_shader(shader);
            }
            gl.bind_attrib_location(program, 0, "pos");
            gl.link_program(program);
            if !gl.get_program_link_status(program) {
                gl.delete_program(program);
                return None;
            }
            let texture = gl.create_texture().ok()?;
            gl.active_texture(glow::TEXTURE0);
            gl.bind_texture(EXTERNAL, Some(texture));
            for param in [glow::TEXTURE_WRAP_S, glow::TEXTURE_WRAP_T] {
                gl.tex_parameter_i32(EXTERNAL, param, glow::CLAMP_TO_EDGE as i32);
            }
            for param in [glow::TEXTURE_MIN_FILTER, glow::TEXTURE_MAG_FILTER] {
                gl.tex_parameter_i32(EXTERNAL, param, glow::LINEAR as i32);
            }
            Some(Self {
                display: display.as_ptr(),
                create,
                destroy,
                bind,
                texture,
                program,
                current: None,
                transfer: 0,
                uniform: gl.get_uniform_location(program, "transfer")?,
                format: GameColor::Sdr,
            })
        }
    }
    pub fn clear(&mut self) -> bool {
        self.current.take().is_some()
    }
    pub fn load(&mut self, gl: &glow::Context, sample: &gst::Sample) -> Option<(u32, u32)> {
        let caps = sample.caps()?.structure(0)?;
        let drm = caps.get::<&str>("drm-format").ok()?;
        let (fourcc, modifier) = match drm.split_once(":0x") {
            Some((code, hex)) => (code, u64::from_str_radix(hex, 16).ok()?),
            None => (drm, 0),
        };
        let code = match fourcc {
            "NV12" => *b"NV12",
            "P010" => *b"P010",
            _ => return None,
        };
        let buffer = sample.buffer()?;
        let meta = buffer.meta::<gstreamer_video::VideoMeta>()?;
        let (w, h) = (meta.width(), meta.height());
        if w == 0 || h == 0 || meta.offset().len() != 2 || meta.stride().len() != 2 {
            return None;
        }
        use gstreamer_video::{VideoColorMatrix, VideoColorRange, VideoColorimetry};
        let color = caps
            .get::<&str>("colorimetry")
            .ok()
            .and_then(|value| value.parse::<VideoColorimetry>().ok());
        let matrix = match color.as_ref().map(|c| c.matrix()) {
            Some(VideoColorMatrix::Bt601) => 0x327F,
            Some(VideoColorMatrix::Bt2020) => 0x3281,
            _ => 0x3280,
        };
        use gstreamer_video::VideoTransferFunction;
        let (transfer, format) = match color.as_ref().map(|c| c.transfer()) {
            Some(VideoTransferFunction::Smpte2084) if matrix == 0x3281 => (1, GameColor::Pq),
            Some(VideoTransferFunction::AribStdB67) if matrix == 0x3281 => (2, GameColor::Hlg),
            _ if fourcc == "P010" => (0, GameColor::Sdr10),
            _ => (0, GameColor::Sdr),
        };
        let range = if color.is_some_and(|c| c.range() == VideoColorRange::Range0_255) {
            0x3282
        } else {
            0x3283
        };
        // EGL_WIDTH, HEIGHT, LINUX_DRM_FOURCC_EXT and color hints.
        let mut attrs = vec![
            0x3057,
            w as i32,
            0x3056,
            h as i32,
            0x3271,
            i32::from_le_bytes(code),
            0x327B,
            matrix,
            0x327C,
            range,
        ];
        for i in 0..2 {
            let (range, skip) = buffer.find_memory(meta.offset()[i]..=meta.offset()[i])?;
            let mem = buffer.peek_memory(range.start);
            let fd = mem
                .downcast_memory_ref::<gstreamer_allocators::DmaBufMemory>()?
                .fd();
            let offset = i32::try_from(mem.offset().checked_add(skip)?).ok()?;
            let plane = 0x3272 + 3 * i as i32;
            let modifier_key = 0x3443 + 2 * i as i32;
            attrs.extend([
                plane,
                fd,
                plane + 1,
                offset,
                plane + 2,
                meta.stride()[i],
                modifier_key,
                modifier as i32,
                modifier_key + 1,
                (modifier >> 32) as i32,
            ]);
        }
        attrs.push(0x3038);
        // SAFETY: all plane descriptors belong to the live sample. EGL borrows
        // them during creation. The texture holds its own reference after bind.
        unsafe {
            let image = (self.create)(
                self.display,
                std::ptr::null_mut(),
                0x3270,
                std::ptr::null_mut(),
                attrs.as_ptr(),
            );
            if image.is_null() {
                return None;
            }
            gl.active_texture(glow::TEXTURE0);
            gl.bind_texture(EXTERNAL, Some(self.texture));
            (self.bind)(EXTERNAL, image);
            (self.destroy)(self.display, image);
            if gl.get_error() != glow::NO_ERROR {
                return None;
            }
        }
        self.transfer = transfer;
        self.format = format;
        self.current = Some(sample.clone());
        Some((w, h))
    }
    pub fn draw(&self, gl: &glow::Context, original: glow::Program) -> bool {
        if self.current.is_none() {
            return false;
        }
        // SAFETY: same current context, viewport and vertex strip as GameSurface.
        unsafe {
            gl.use_program(Some(self.program));
            gl.uniform_1_i32(Some(&self.uniform), self.transfer);
            gl.draw_arrays(glow::TRIANGLE_STRIP, 0, 4);
            gl.use_program(Some(original));
        }
        true
    }
}
