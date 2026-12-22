#!/bin/sh
# The upstream Vulkan Video encoders depend on the GStreamer patches shipped
# with the pinned compositor. Build only the Vulkan library and plugin.
set -eu
archive=$1
patches=$2
dest=$3
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
mkdir -p subprojects/gst-plugins-bad
tar -xf "$archive" -C subprojects/gst-plugins-bad --strip-components=1
while read -r patch; do
    case "$patch" in
        ''|'#'*) continue ;;
    esac
    git apply "$patches/$patch"
done < "$patches/series"
cd subprojects/gst-plugins-bad
meson setup build --buildtype=release --wrap-mode=nodownload \
    -Dauto_features=disabled -Dvulkan=enabled -Dvulkan-video=enabled \
    -Ddoc=disabled -Dexamples=disabled -Dtests=disabled
ninja -C build -j"${JOBS:-4}" ext/vulkan/libgstvulkan.so
test -n "$(find build/ext/vulkan -name '*vkh264enc.c.o' -print -quit)"
test -n "$(find build/ext/vulkan -name '*vkh265enc.c.o' -print -quit)"
test -n "$(find build/ext/vulkan -name '*vkav1enc.c.o' -print -quit)"
mkdir -p "$dest"
install -m 755 build/ext/vulkan/libgstvulkan.so "$dest/"
install -m 755 build/gst-libs/gst/vulkan/libgstvulkan-1.0.so.0 "$dest/libgstvulkan-1.0.so.0"
