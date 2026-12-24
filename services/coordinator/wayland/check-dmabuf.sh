#!/bin/sh
# Run in a disposable Coordinator container with the production GPU and driver.
# Check the actual pixels. A corrupt GL/CUDA import can still negotiate and reach EOS.
set -eu
unset WAYLAND_DISPLAY
export GST_GL_WINDOW=surfaceless GST_GL_PLATFORM=egl GST_GL_API=opengl
export XDG_RUNTIME_DIR="$(mktemp -d)"
cd "$XDG_RUNTIME_DIR"
trap 'rm -rf "$XDG_RUNTIME_DIR"' EXIT
node=${1:-/dev/dri/renderD128}
format=${2:-BGRA}
case "$format" in
  NV12)
    set -- cuda-device-id="${CUDA_DEVICE_ID:-0}" \
      ! 'video/x-raw(memory:CUDAMemory),format=NV12,colorimetry=bt709,interlace-mode=progressive,width=2404,height=1080,framerate=60/1'
    ;;
  CUDA)
    set -- cuda-device-id="${CUDA_DEVICE_ID:-0}" \
      ! 'video/x-raw(memory:CUDAMemory),format=BGRA,width=2404,height=1080,framerate=60/1'
    ;;
  BGRA|RGBA)
    set -- ! 'video/x-raw(memory:DMABuf),format=DMA_DRM,width=2404,height=1080,framerate=60/1' \
      ! glupload ! glcolorconvert ! "video/x-raw(memory:GLMemory),format=$format" ! cudaupload
    ;;
  *) exit 2 ;;
esac

timeout 12 gst-launch-1.0 -q waylanddisplaysrc render_node="$node" num-buffers=180 "$@" \
  ! cudaconvertscale ! 'video/x-raw(memory:CUDAMemory),format=NV12' \
  ! cudadownload ! video/x-raw ! videoconvert ! videoscale \
  ! video/x-raw,format=RGB,width=140,height=64,pixel-aspect-ratio=1/1 \
  ! filesink location=frames.rgb >capture.log 2>&1 &
capture=$!
for i in $(seq 1 120); do
  for socket in wayland-*; do
    if [ -S "$socket" ]; then export WAYLAND_DISPLAY="$socket"; break 2; fi
  done
  sleep 0.05
done
if [ -z "${WAYLAND_DISPLAY:-}" ]; then tail capture.log; exit 1; fi
# The Wayland socket appears before Smithay advertises the first output.
sleep 0.4
timeout 4 gst-launch-1.0 -q videotestsrc is-live=true pattern=smpte \
  ! video/x-raw,width=2404,height=1080,format=BGRx ! waylandsink >client.log 2>&1 &
client=$!
wait "$capture" || { tail capture.log; exit 1; }
if [ "$format" = NV12 ]; then
  grep -q 'CUDA array to NV12 active' capture.log || { tail capture.log; exit 1; }
fi
wait "$client" || true

# Sample the centres of seven SMPTE bars, away from borders and cursor.
# RGB bit masks in order are white, yellow, cyan, green, magenta, red, blue.
od -An -v -tu1 frames.rgb | awk '
BEGIN {split("7 6 3 2 5 4 1", expected)}
{
  for (i=1; i<=NF; i++) {
    offset=(n++ % (140*64*3)) - 140*20*3
    if (offset<0 || offset>=420 || int(offset/3)%20!=10) continue
    bar=int(offset/60)+1
    if (offset%3==0) mask=0
    mask=2*mask+($i>128)
    if (offset%3==2) {
      if (bar==1) correct=0
      if (mask==expected[bar]) correct++
      if (correct==7) good++
    }
  }
}
END {print good+0, "frames with correct SMPTE bars"; exit (good<5)}' || { tail client.log; exit 1; }
