#!/bin/sh
set -eu
git apply /tmp/gst-wayland-display-initial-size.patch
git apply /tmp/gst-wayland-display-pacing.patch
git apply /tmp/gst-wayland-display-timing.patch
git apply /tmp/gst-wayland-display-nv12.patch
git apply /tmp/gst-wayland-display-readback.patch
cp /tmp/nv12.rs /tmp/nv12.cu wayland-display-core/src/utils/allocator/cuda/

# The driver loads at runtime. The plugin and its core crate both need CUDA.
set -- --locked --release -p gst-plugin-wayland-display
case "${GST_WAYLAND_CUDA:-auto}" in
  auto) if pkg-config --exists gstreamer-cuda-1.0; then GST_WAYLAND_CUDA=1; fi ;;
  1) pkg-config --exists gstreamer-cuda-1.0 ;;
  0) ;;
  *) echo "Invalid GST_WAYLAND_CUDA build argument" >&2; exit 2 ;;
esac
if [ "${GST_WAYLAND_CUDA:-auto}" = 1 ]; then
  set -- "$@" --features cuda,wayland-display-core/cuda
fi
cargo build "$@"
install -Dm755 target/release/libgstwaylanddisplaysrc.so /output/libgstwaylanddisplaysrc.so
