#!/usr/bin/env bash
# Build the emulator without a network or bundled FFmpeg binaries.
set -euo pipefail

unpack() {
    mkdir -p "$2"
    tar -xf "$1" --strip-components=1 -C "$2"
}

unpack /dl/kyty.tar.gz .
for archive in /dl/3rdparty/*.tar.gz; do
    unpack "$archive" "3rdparty/$(basename "$archive" .tar.gz)"
done
flags=()
for archive in /dl/deps/*.tar.gz; do
    name=$(basename "$archive" .tar.gz)
    [[ $name != zycore ]] || continue
    unpack "$archive" "deps/$name"
    flags+=("-DFETCHCONTENT_SOURCE_DIR_${name^^}=$PWD/deps/$name")
done
unpack /dl/deps/zycore.tar.gz deps/zydis/dependencies/zycore
git -C deps/zarchive_source apply --ignore-whitespace "$PWD/3rdparty/patches/zarchive-reader.patch"
mkdir -p out/_deps/noto-sans
cp /dl/fonts/* out/_deps/noto-sans/

sed -i '/^if (NOT TARGET FFmpeg::ffmpeg)/i \
find_package(PkgConfig REQUIRED)\n\
pkg_check_modules(KYTY_FFMPEG REQUIRED IMPORTED_TARGET GLOBAL libavformat libavcodec libavutil libswscale libswresample libavfilter libavdevice)\n\
add_library(FFmpeg::ffmpeg ALIAS PkgConfig::KYTY_FFMPEG)' 3rdparty/CMakeLists.txt

cmake -S . -B out -G Ninja -DKYTY_BUILD_LAUNCHER=OFF -DSDL_X11_XSCRNSAVER=OFF -DCMAKE_C_COMPILER=clang \
    -DCMAKE_CXX_COMPILER=clang++ -DCMAKE_BUILD_TYPE=Release \
    -DFETCHCONTENT_FULLY_DISCONNECTED=ON -DCMAKE_POLICY_VERSION_MINIMUM=3.5 "${flags[@]}"
cmake --build out --target kyty_emulator --parallel 3
