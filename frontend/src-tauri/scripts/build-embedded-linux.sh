#!/usr/bin/env bash
set -euo pipefail
if [[ "$(uname -s)" != Linux ]]; then
  echo "The embedded Wayland player is a Linux build target." >&2
  exit 1
fi
cd "$(dirname "$0")/../.."
TAURI_ENV_PLATFORM=linux yarn build
cd src-tauri
cargo build --release --locked --features custom-protocol,libmpv,gamestream --bin streamarr
