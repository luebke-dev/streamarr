#!/bin/bash
set -e

# Standalone workers use a Docker secret. Keep it out of Compose inspection.
if [[ -n "${COORDINATOR_JWT_SECRET_FILE:-}" ]]; then
    COORDINATOR_JWT_SECRET="$(cat -- "$COORDINATOR_JWT_SECRET_FILE")"
    if (( ${#COORDINATOR_JWT_SECRET} < 32 )); then
        echo 'A Coordinator signing key must contain at least 32 characters.' >&2
        exit 1
    fi
    export COORDINATOR_JWT_SECRET
fi

# Ensure runtime directories exist
STATE_DIR="${COORDINATOR_STATE_DIR:-/etc/coordinator}"
mkdir -p "$STATE_DIR"
mkdir -p "$XDG_RUNTIME_DIR"

echo "☀️  Coordinator starting..."
echo "   State dir:   $STATE_DIR"
echo "   HTTP port:   ${COORDINATOR_HTTP_PORT:-8080}"
echo "   Log level:   ${RUST_LOG:-info}"

# The bundled media runner can operate on a CPU-only host. Avoid creating a
# PulseAudio daemon or performing WebRTC plugin discovery there.
if [[ "${COORDINATOR_GAME_CONTAINERS:-}" == 0 && "${COORDINATOR_MEDIA_ENABLED:-}" == 1 ]]; then
    exec coordinator "$@"
fi

# ── Verify GStreamer ─────────────────────────────────────────────────────────
if command -v gst-inspect-1.0 &>/dev/null; then
    echo "   GStreamer:   $(gst-inspect-1.0 --version | head -1)"

    REQUIRED_ELEMENTS="videotestsrc videoconvert x264enc rtph264pay opusenc webrtcbin"
    MISSING=""
    for elem in $REQUIRED_ELEMENTS; do
        if ! gst-inspect-1.0 "$elem" &>/dev/null; then
            MISSING="$MISSING $elem"
        fi
    done

    if [ -n "$MISSING" ]; then
        echo "   ⚠  Missing GStreamer elements:$MISSING"
    else
        echo "   ✔  All required GStreamer elements available"
    fi

    # Check for waylanddisplaysrc
    if gst-inspect-1.0 waylanddisplaysrc &>/dev/null; then
        echo "   ✔  waylanddisplaysrc available (Smithay compositor)"
    else
        echo "   ⚠  waylanddisplaysrc not found — Docker containers won't work"
    fi

    # HW encoders
    HW_ENCODERS="vaapih264enc vah264enc nvh264enc"
    HW_FOUND=""
    for enc in $HW_ENCODERS; do
        if gst-inspect-1.0 "$enc" &>/dev/null; then
            HW_FOUND="$HW_FOUND $enc"
        fi
    done
    if [ -n "$HW_FOUND" ]; then
        echo "   ✔  HW encoders:$HW_FOUND"
    else
        echo "   ℹ  No HW encoders found, using software encoding (x264)"
    fi
else
    echo "   ⚠  GStreamer not found"
fi

# The coordinator reaches Docker only through the private runtime socket.
# Audio daemons are created per session at launch.
exec coordinator "$@"
