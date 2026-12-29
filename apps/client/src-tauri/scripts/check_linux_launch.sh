#!/usr/bin/env bash
# Only for disposable CI environments. Each package starts with its own profile.
set -euo pipefail

format=${1:?expected deb, appimage or flatpak}
# The document portal can still be unmounting XDG_RUNTIME_DIR/doc when the
# GUI exits. Let the disposable runner clean up its temp directory afterwards.
# Flatpak creates additional Unix sockets below this path. Keep it short.
sandbox=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/test.XXXXXX")
export GDK_BACKEND=x11 NO_AT_BRIDGE=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1 WEBKIT_DISABLE_COMPOSITING_MODE=1
export HOME="$sandbox" XDG_RUNTIME_DIR="$sandbox/run"
export XDG_CONFIG_HOME="$sandbox/.config" XDG_CACHE_HOME="$sandbox/.cache"
export XDG_DATA_HOME="$sandbox/.local/share"
mkdir -m 700 "$XDG_RUNTIME_DIR"
profile="$XDG_CONFIG_HOME/media.streamarr.desktop"
log="$XDG_DATA_HOME/media.streamarr.desktop/logs/streamarr-desktop.log"

case "$format" in
  deb)
    command -v Streamarr
    app=(Streamarr)
    ;;
  appimage)
    image=$(realpath "${2:?expected an AppImage}")
    cd "$sandbox"
    "$image" --appimage-extract >/dev/null
    export APPIMAGE="$image" APPDIR="$sandbox/squashfs-root"
    grep -aqF __TAURI_BUNDLE_TYPE_VAR_APP "$APPDIR/usr/bin/Streamarr"
    for lib in libmpv.so.2 libgstwebrtc.so libgstnice.so libgstlibav.so libgstvideoparsersbad.so libSDL2-2.0.so.0; do
      test -n "$(find "$APPDIR/usr" -name "$lib" -print -quit)" || {
        echo "AppImage is missing $lib" >&2
        exit 1
      }
    done
    app=("$APPDIR/AppRun")
    ;;
  flatpak)
    id=dev.luebke.streamarr
    export FLATPAK_USER_DIR="$XDG_DATA_HOME/flatpak"
    flatpak --user install --noninteractive -y --no-deps --bundle "${2:?expected a Flatpak}"
    # Test the deployed runtime as well as the SDK used by flatpak-builder.
    flatpak run --user --command=sh "$id" -ec '
      test -f /.flatpak-info
      mpv --version
      for element in webrtcbin nicesrc avdec_h264 h264parse rtph264depay; do
        gst-inspect-1.0 "$element" > /dev/null
      done
    '
    app=(flatpak run --user --env=GDK_BACKEND=x11 --env=WEBKIT_DISABLE_DMABUF_RENDERER=1
         --env=WEBKIT_DISABLE_COMPOSITING_MODE=1 "$id")
    profile="$HOME/.var/app/$id/config/media.streamarr.desktop"
    log="$HOME/.var/app/$id/data/media.streamarr.desktop/logs/streamarr-desktop.log"
    ;;
  *) exit 2 ;;
esac

status=0
timeout -k 5 45 xvfb-run -a dbus-run-session -- "${app[@]}" >"$sandbox/app.log" 2>&1 || status=$?
if [[ "$status" != 124 ]] || ! grep -q 'Konfiguration:' "$sandbox/app.log" "$log" 2>/dev/null ||
   [[ ! -s "$profile/profiles.json" ]]; then
  tail -n 50 "$sandbox/app.log" >&2
  echo "Streamarr $format failed its first launch (status $status)" >&2
  exit 1
fi
echo "Streamarr $format opened with a fresh profile."
