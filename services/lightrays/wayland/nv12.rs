//! CUDA texture conversion for a single compositor output. The EGL array is
//! owned by CUDAImage. Every consumer gets a reference to the completed
//! NV12 memory, never to the compositor target that will be rendered again.
use super::*;
use gst_video::{VideoFormat, VideoInfo, VideoMeta};
use std::ffi::{CString, c_char};

type Handle = *mut c_void;

// CUDA driver ABI (CUDA_RESOURCE_DESC array member and CUDA_TEXTURE_DESC).
#[repr(C)]
struct Resource {
    kind: u32,
    array: CUarray,
    reserved: [u32; 30],
    flags: u32,
}
#[repr(C)]
struct Texture {
    address: [u32; 3],
    filter: u32,
    flags: u32,
    reserved: [u32; 21],
}
unsafe extern "C" {
    fn gst_cuda_nvrtc_compile(source: *const c_char) -> *mut c_char;
    fn CuModuleLoadData(module: *mut Handle, data: *const c_void) -> CUresult;
    fn CuModuleUnload(module: Handle) -> CUresult;
    fn CuModuleGetFunction(function: *mut Handle, module: Handle, name: *const c_char) -> CUresult;
    fn CuTexObjectCreate(
        texture: *mut u64,
        resource: *const Resource,
        desc: *const Texture,
        view: *const c_void,
    ) -> CUresult;
    fn CuTexObjectDestroy(texture: u64) -> CUresult;
    fn CuLaunchKernel(
        function: Handle,
        gx: u32,
        gy: u32,
        gz: u32,
        bx: u32,
        by: u32,
        bz: u32,
        shared: u32,
        stream: CUstream,
        args: *mut Handle,
        extra: *mut Handle,
    ) -> CUresult;
    fn CuStreamSynchronize(stream: CUstream) -> CUresult;
}

#[derive(Debug)]
pub(crate) struct Converter {
    context: *mut GstCudaContext,
    module: Handle,
    function: Handle,
    texture: u64,
    width: u32,
    height: u32,
}

impl Drop for Converter {
    fn drop(&mut self) {
        unsafe {
            if gst_cuda_context_push(self.context) != glib_ffi::GFALSE {
                if self.texture != 0 {
                    CuTexObjectDestroy(self.texture);
                }
                if !self.module.is_null() {
                    CuModuleUnload(self.module);
                }
                gst_cuda_context_pop(ptr::null_mut());
            }
            gst_ffi::gst_object_unref(self.context.cast());
        }
    }
}

impl Converter {
    pub(crate) fn new(
        frame: &CUeglFrame,
        ctx: &CUDAContext,
        width: u32,
        height: u32,
    ) -> Result<Self, String> {
        if frame.frame_type != 0
            || frame.plane_count != 1
            || frame.width != width
            || frame.height != height
            || !width.is_multiple_of(2)
            || !height.is_multiple_of(2)
            || width == 0
            || height == 0
            || frame.num_channels != 4
            || frame.cu_format != 1
        {
            return Err(format!(
                "Unsupported CUDA array {}x{}, type {}, channels {}, format {}",
                frame.width, frame.height, frame.frame_type, frame.num_channels, frame.cu_format
            ));
        }
        let array = unsafe { frame.frame.p_array[0] };
        if array.is_null() {
            return Err("Missing compositor array".into());
        }
        let mut result = Self {
            context: unsafe { gst_ffi::gst_object_ref(ctx.ptr.cast()).cast() },
            module: ptr::null_mut(),
            function: ptr::null_mut(),
            texture: 0,
            width,
            height,
        };
        let source = CString::new(include_str!("nv12.cu")).unwrap();
        let ptx = unsafe { gst_cuda_nvrtc_compile(source.as_ptr()) };
        if ptx.is_null() {
            return Err("NVRTC compilation failed".into());
        }
        let loaded = cuda_call(unsafe { CuModuleLoadData(&mut result.module, ptx.cast()) });
        unsafe { glib_ffi::g_free(ptx.cast()) };
        loaded?;
        cuda_call(unsafe {
            CuModuleGetFunction(&mut result.function, result.module, c"to_nv12".as_ptr())
        })?;
        let resource = Resource {
            kind: 0,
            array,
            reserved: [0; 30],
            flags: 0,
        };
        // Clamp, point filtering, unnormalized coordinates, integer channels.
        let desc = Texture {
            address: [1; 3],
            filter: 0,
            flags: 1,
            reserved: [0; 21],
        };
        cuda_call(unsafe {
            CuTexObjectCreate(&mut result.texture, &resource, &desc, ptr::null())
        })?;
        Ok(result)
    }

    pub(crate) fn convert(
        &self,
        ctx: &CUDAContext,
        pool: Option<GstBufferPool>,
    ) -> Result<gst::Buffer, Box<dyn std::error::Error>> {
        let mut buffer = if let Some(pool) = pool {
            let mut raw = ptr::null_mut();
            let flow = unsafe {
                gst_ffi::gst_buffer_pool_acquire_buffer(pool.cast(), &mut raw, ptr::null_mut())
            };
            match flow {
                gst_ffi::GST_FLOW_OK if !raw.is_null() => unsafe {
                    gst::Buffer::from_glib_full(raw)
                },
                // A frame can still be in flight when the source flushes its pool.
                // Finish that frame using the standalone CUDA allocation below.
                gst_ffi::GST_FLOW_FLUSHING => return self.convert(ctx, None),
                _ => return Err("NV12 buffer pool unavailable".into()),
            }
        } else {
            let info = VideoInfo::builder(VideoFormat::Nv12, self.width, self.height).build()?;
            let stream = ctx.stream().map_or(ptr::null_mut(), |s| s.stream);
            let mem = unsafe {
                gst_cuda_allocator_alloc(ptr::null_mut(), ctx.ptr, stream, info.to_glib_none().0)
            };
            if mem.is_null() {
                return Err("NV12 allocation failed".into());
            }
            let mut b = gst::Buffer::new();
            b.make_mut()
                .append_memory(unsafe { gst::Memory::from_glib_full(mem) });
            b
        };
        let mem = unsafe { gst_ffi::gst_buffer_peek_memory(buffer.as_mut_ptr(), 0) };
        if mem.is_null() || unsafe { gst_is_cuda_memory(mem) } == glib_ffi::GFALSE {
            return Err("Expected CUDA memory".into());
        }
        let video = GstCudaMemory::from_gst_memory(mem)
            .unwrap()
            .video_info_safe();
        if video.format() != VideoFormat::Nv12
            || video.width() != self.width
            || video.height() != self.height
            || video.stride().iter().any(|&v| v < self.width as i32)
        {
            return Err("NV12 layout mismatch".into());
        }
        let mut map: gst_ffi::GstMapInfo = unsafe { std::mem::zeroed() };
        if unsafe { gst_ffi::gst_memory_map(mem, &mut map, gst_ffi::GST_MAP_WRITE | GST_MAP_CUDA) }
            == glib_ffi::GFALSE
        {
            return Err("Cannot map NV12 CUDA memory".into());
        }
        for (plane, rows) in [self.height, self.height / 2].into_iter().enumerate() {
            let bytes = u64::from(rows) * video.stride()[plane] as u64;
            if bytes > i32::MAX as u64
                || map.data.is_null()
                || map.size.saturating_sub(video.offset()[plane]) < bytes as usize
            {
                unsafe { gst_ffi::gst_memory_unmap(mem, &mut map) };
                return Err("Invalid CUDA plane bounds".into());
            }
        }
        let stream = ctx.stream().map_or(ptr::null_mut(), |s| unsafe {
            gst_cuda_stream_get_handle(s.stream)
        });
        let mut texture = self.texture;
        let mut y = map.data as u64 + video.offset()[0] as u64;
        let mut uv = map.data as u64 + video.offset()[1] as u64;
        let (mut width, mut height) = (self.width, self.height);
        let (mut sy, mut suv) = (video.stride()[0], video.stride()[1]);
        let mut args = [
            (&raw mut texture).cast(),
            (&raw mut y).cast(),
            (&raw mut uv).cast(),
            (&raw mut width).cast(),
            (&raw mut height).cast(),
            (&raw mut sy).cast(),
            (&raw mut suv).cast(),
        ];
        // The GL target can be reused as soon as we return. Complete all texture
        // reads before handing back ownership and publishing the output.
        let result = cuda_call(unsafe {
            CuLaunchKernel(
                self.function,
                width.div_ceil(32),
                height.div_ceil(16),
                1,
                16,
                8,
                1,
                0,
                stream,
                args.as_mut_ptr(),
                ptr::null_mut(),
            )
        })
        .and_then(|_| cuda_call(unsafe { CuStreamSynchronize(stream) }));
        unsafe { gst_ffi::gst_memory_unmap(mem, &mut map) };
        result?;
        if buffer.meta::<VideoMeta>().is_none() {
            VideoMeta::add_full(
                buffer.make_mut(),
                gst_video::VideoFrameFlags::empty(),
                video.format(),
                self.width,
                self.height,
                video.offset(),
                video.stride(),
            )?;
        }
        Ok(buffer)
    }
}
