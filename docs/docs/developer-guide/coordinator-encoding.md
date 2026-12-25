---
description: Compare CUDA, Vulkan Video and OpenGL capture paths on a test runner.
---

# GPU encoding in Coordinator

Run the build commands from [services/coordinator](https://github.com/luebke-dev/streamarr/tree/main/services/coordinator).
For a production server, use the [GPU configuration guide](../administration/coordinator.md#give-docker-access-to-a-gpu).

## NVIDIA and CUDA

On NVIDIA hosts, make the driver-compatible NVRTC library and its matching
builtins available to the container. Check `gst-inspect-1.0 cudaconvertscale`
inside the running container. With CUDA support, Coordinator uploads RGBx once
per peer and keeps scaled NV12 frames in GPU memory through NVENC.
Set `COORDINATOR_DISABLE_CUDA_CONVERT=1` to use CPU conversion for comparison.
System-memory capture is the default. To use native CUDA capture, build
with the GStreamer CUDA development library (build argument
`GST_WAYLAND_CUDA=1` requires it, `auto` detects it, `0` disables it).
Use `COORDINATOR_CUDA_DEVICE=0` for the first visible NVIDIA GPU after running
`sh wayland/check-dmabuf.sh /dev/dri/renderD129 CUDA` in an isolated container
with the same driver and devices. Substitute the host render node. For a
different GPU also set `CUDA_DEVICE_ID` in the test. The native path skips
GStreamer GL upload and shares BGRA CUDA buffers across peers. The pinned
compositor copies EGL data into device memory once and each encoder converts
to its own output format. Regular video frames stay on the GPU. Session
previews still require a CPU readback. Unset `COORDINATOR_CUDA_DEVICE` to
return to the configured DMA-BUF or system-memory path.

For 8-bit 4:2:0 streams, test the direct CUDA array path with
`sh wayland/check-dmabuf.sh /dev/dri/renderD129 NV12` and set
`COORDINATOR_CUDA_NV12=1` alongside `COORDINATOR_CUDA_DEVICE=0` if it passes.
This requires a compatible EGL array and NVRTC at runtime. One kernel reads
the compositor texture and writes shared BT.709 NV12 buffers. This skips
the BGRA staging copy. Peers requesting another size still need scaling.
Odd dimensions and older plugins use BGRA. Leave this option off for 4:4:4.
Unset it to revert after a driver or NVRTC failure.

Example Compose override for a host with CUDA 12.9. Set `NVRTC_LIB_DIR`
to the directory containing both libraries. Match the builtins filename
to your installed toolkit and use a driver compatible with that toolkit.

```yaml
services:
  coordinator:
    volumes:
      - ${NVRTC_LIB_DIR}/libnvrtc.so.12:/usr/local/lib/nvrtc/libnvrtc.so:ro
      - ${NVRTC_LIB_DIR}/libnvrtc-builtins.so.12.9:/usr/local/lib/nvrtc/libnvrtc-builtins.so.12.9:ro
    environment:
      LD_LIBRARY_PATH: /usr/local/lib/nvrtc:/usr/local/nvidia/lib:/usr/local/nvidia/lib64
```

## OpenGL and DMA-BUF

For the GL alternative, on an NVIDIA host with EGL, GStreamer
GL and CUDA interop, opt into shared DMA-BUF capture with
`COORDINATOR_DMABUF=1`, `GST_GL_WINDOW=surfaceless`, `GST_GL_PLATFORM=egl`
and `GST_GL_API=opengl`. The compositor imports DMA-BUF into GL and converts
to BGRA before uploading to CUDA. This avoids a CPU round trip for video.
GPU texture conversion still takes place. Check actual game imagery before
enabling this configuration permanently. Unset `COORDINATOR_DMABUF` to revert.

Run `sh wayland/check-dmabuf.sh /dev/dri/renderD129` in a disposable container
with the same GPU devices and driver mounted, substituting your render node.
The test draws SMPTE bars on a temporary Wayland output and checks pixel
values after CUDA conversion. Passing `RGBA` as a second argument reproduces
the previous path for comparison. On our RTX 5090 the AB24 texture passed
through GL without conversion and produced corrupt video despite successful
caps negotiation. BGRA forces GL to materialize the converted texture.
This is separate from the [Wolf fourcc fix](https://github.com/games-on-whales/wolf/pull/425),
already included in the pinned compositor revision.

## Vulkan Video

Enable **Prefer Vulkan Video (experimental)** in **Admin → Coordinator → Game launch defaults**. This changes capture and encoding for new games. Games can still use their own graphics API. Existing installations retain their capture settings by default.

The runner needs access to a render node, a working Vulkan ICD for that GPU and a driver with Vulkan Video encode support. For NVIDIA containers, make the graphics and video driver libraries and the vendor ICD available via the NVIDIA runtime. Check `gst-inspect-1.0 vulkandownload` and the Vulkan encoder factories inside the container. A software Vulkan device alone is insufficient.

Coordinator probes H.264, HEVC and AV1 by encoding frames at launch. It also checks readback for previews. A failed initialization retries the existing capture path before the game starts. Inspect the active session’s `capture` field or the runner log to check which path was selected.

One receiver at the original size can send NV12 images from the compositor to the encoder on the same Vulkan device without a round trip through system memory. This path supports 8-bit SDR, dynamic bitrate and frame pacing. It uses a fixed frame size. An explicit size change rebuilds the receiving pipeline with scaling. Additional and scaled receivers, unsupported codec combinations and broadcasts share one CPU readback per frame. Previews request a readback only when needed. Vulkan AV1 uses a single tile with a maximum width of 4096 pixels. For wider output, use HEVC or another encoder.

Build both the runner and its plugins with `docker build -f Containerfile .` from `services/coordinator`. Use `--target gst-wl-builder` for the plugins alone. Renovate tracks the compositor's `stable` branch. The build pins a specific commit and applies its GStreamer patches to the Vulkan library and plugin. The local patches in `wayland/build-wayland.sh` cover initial window size, pacing, timing and CUDA NV12.

The upstream compositor requests readable Vulkan images and can fall back to encode-only images on some drivers. When updating the pin, test preview readback as well as encoding on the target GPU. The image build checks plugin registration without a GPU.

To check an isolated GPU runner, use the test binary built with `cargo test --locked --no-run` inside a disposable container with the same plugins, `gst-launch-1.0`, video decoders and an empty runtime directory. Substitute the host render node. The test uses a synthetic Wayland client and loops RTP back through a decoder. It starts no game and needs no network access.

```sh
export XDG_RUNTIME_DIR="$(mktemp -d /tmp/coordinator-qa.XXXXXX)"
# Allow the dedicated PulseAudio user to traverse this empty test directory.
chmod 0711 "$XDG_RUNTIME_DIR"
export COORDINATOR_RENDER_NODE=/dev/dri/renderD128
TEST_VULKAN=1 TEST_CODEC=hevc TEST_WIDTH=2560 TEST_HEIGHT=1440 TEST_FPS=120 \
  ./check-runner --exact pipeline::hardware::synthetic_session --ignored --nocapture
```

For each run, create a fresh runtime directory and check the reported encoder name.

| Test | Options |
| --- | --- |
| Configured baseline | `TEST_VULKAN=0` |
| Repeated launches | `TEST_CYCLES=3` |
| Two simultaneous games on the same GPU, one using each path | `TEST_OVERLAP=1` |
| Local H.264/AAC broadcast from a private PulseAudio monitor | `TEST_BROADCAST=1` |
| A Vulkan display with AV1 beyond the single-tile width, on a host with NVENC AV1 | `TEST_VULKAN=1 TEST_CODEC=av1 TEST_WIDTH=5120 TEST_HEIGHT=1440 TEST_EXPECT_TRANSFER=1` |
| Recovery if a registered Vulkan driver is missing | `TEST_VULKAN=1 TEST_FALLBACK=1 VK_DRIVER_FILES=/tmp/no-such-driver.json GST_REGISTRY_UPDATE=no` |

For a throughput comparison, set `TEST_SAMPLES=360` on both runs. That mode measures encoded output after warm-up and skips decoding and secondary viewers. Repeat the runs at the same size, codec, frame rate and GPU load. These measurements cover the runner up to encoder output. Network and display latency require a separate client test.
