#!/usr/bin/env bash
# Common contract for every runner. Coordinator owns audio, input and streaming.
set -euo pipefail
umask 077
export HOME=/home/retro XDG_CONFIG_HOME=/home/retro/.config
if (( EUID != 1000 )); then
    echo "Runner needs its unprivileged user (1000)." >&2
    exit 77
fi
if [[ ! -w $HOME ]]; then
    echo "The session home must be writable by the runner." >&2
    exit 73
fi
mkdir -p "$XDG_CONFIG_HOME"
# The explicit command prevents an older runner from using its bundled Wine
# for a pinned game. The agent checks the selected package before wineboot.
if [[ ${1:-} == wine-pinned ]]; then
    : "${STREAMARR_WINE_VERSION:?Missing Wine version}"
    : "${STREAMARR_RUNTIME_PACKAGE:?Missing Wine package}"
    set -- wine
fi
# The session bind contains only the host listeners and is owned by Coordinator.
# D-Bus, Sway and Wine need their own 0700 runtime directory. Pulse uses the
# absolute PULSE_SERVER path and keeps its per-session listener.
if [[ ${XDG_RUNTIME_DIR:-} == /tmp/sockets && ! -O /tmp/sockets ]]; then
    XDG_RUNTIME_DIR=$(mktemp -d /tmp/streamarr-runtime.XXXXXXXX)
    export XDG_RUNTIME_DIR
    if [[ -n ${WAYLAND_DISPLAY:-} ]]; then
        [[ $WAYLAND_DISPLAY =~ ^[A-Za-z0-9_-]+$ && -S /tmp/sockets/$WAYLAND_DISPLAY ]] || exit 78
        ln -s "/tmp/sockets/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    fi
fi
# NVIDIA Container Toolkit can inject the host's multiarch layout into a
# non-multiarch runner. Keep Mesa in the search path for mixed-GPU hosts.
if [[ -z ${GBM_BACKENDS_PATH:-} && -e /usr/lib/x86_64-linux-gnu/gbm/nvidia-drm_gbm.so ]]; then
    export GBM_BACKENDS_PATH=/usr/lib/x86_64-linux-gnu/gbm:/usr/lib/gbm
fi
if [[ ${1:-} == sway-session && ( ${2:-} == linux || ${2:-} == wine ) ]]; then
    # Sway runs this once its display and control socket are ready.
    trap 'swaymsg exit >/dev/null 2>&1 || true' EXIT
    /usr/bin/python3 -I -S -B /opt/streamarr/agent.pyz session "$2"
    exit
fi
if [[ -n ${STREAMARR_LAUNCHER:-} && $1 != linux && $1 != wine ]]; then
    echo "This runner does not accept a launcher." >&2
    exit 64
fi
case "$1" in
    linux|wine)
        # Keep the whole first-run installer, account login and game in one
        # compositor. Never pass command text to a shell for evaluation.
        if [[ ${RUN_SWAY:-0} == 1 ]]; then
            width=${GAMESCOPE_WIDTH:-1920}
            height=${GAMESCOPE_HEIGHT:-1080}
            [[ $width =~ ^[0-9]+$ && $height =~ ^[0-9]+$ ]] || exit 64
            config=$(mktemp)
            cat >"$config" <<EOF
output * mode ${width}x${height}
default_border none
default_floating_border none
xwayland enable
exec /opt/streamarr/start.sh sway-session $1
EOF
            exec dbus-run-session -- env WLR_BACKENDS=wayland WLR_WL_OUTPUTS=1 \
                sway --unsupported-gpu -c "$config"
        fi
        read -ra flags <<< "${GAMESCOPE_ARGS:-}"
        exec dbus-run-session -- gamescope -W "${GAMESCOPE_WIDTH:-1920}" \
            -H "${GAMESCOPE_HEIGHT:-1080}" -r "${GAMESCOPE_REFRESH:-60}" \
            "${flags[@]}" -- /usr/bin/python3 -I -S -B /opt/streamarr/agent.pyz session "$1"
        ;;
    retro) exec /opt/streamarr/retroarch.sh ;;
    base) exec /usr/bin/python3 -I -S -B /opt/streamarr/agent.pyz check ;;
    *) exec /opt/streamarr/standalone.sh "$1" ;;
esac
