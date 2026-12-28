#!/usr/bin/env bash
# No network. The Rust test replaces all outbound HTTP responses with fixtures.
set -euo pipefail
cd "$(dirname "$0")/.."
export STREAMARR_TEST_PYTHON="${STREAMARR_TEST_PYTHON:-$(command -v python3)}"
STREAMARR_FIXTURE_DIR=$(mktemp -d)
export STREAMARR_FIXTURE_DIR
trap 'rm -rf -- "$STREAMARR_FIXTURE_DIR"' EXIT
ffmpeg -v error -nostdin -f lavfi -i sine=1000:duration=12 -c:a aac "$STREAMARR_FIXTURE_DIR/recording.m4a"
ffmpeg -v error -nostdin -f lavfi -i testsrc2=s=160x90:r=15:d=12 -i "$STREAMARR_FIXTURE_DIR/recording.m4a" \
    -c:v libx264 -c:a copy "$STREAMARR_FIXTURE_DIR/trailer.mp4"
"$STREAMARR_TEST_PYTHON" -B tests/make_fixture.py
cargo test --locked --offline offline_pipeline -- --ignored
