#!/usr/bin/env bash
# The image selects one emulator. The API only supplies a read-only game file.
set -euo pipefail

rom=${STREAMARR_GAME_FILE:?A game path is required}
if [[ "$rom" != /rom/* || ! -f "$rom" || -L "$rom" || $(realpath -e -- "$rom") != "$rom" ]]; then
    echo "Expected a mounted game under /rom" >&2
    exit 64
fi
mkdir -p "$XDG_CONFIG_HOME"
cd "$HOME"
case "$1:${rom,,}" in
    switch:*.nro|switch:*.nsp|switch:*.xci)
        command=(/opt/ryujinx/Ryujinx -f "$rom")
        ;;
    switch2:*.nro)
        mkdir -p "$HOME/save"
        command=(/opt/NeXo2 "$rom")
        ;;
    ps5:*.elf|ps5:*.zar)
        command=(/opt/kyty/kyty_emulator --game "$rom" --fullscreen)
        ;;
    xboxone:/rom/appxmanifest.xml|xboxseries:/rom/appxmanifest.xml)
        model=xbox_one
        if [[ "$1" == xboxseries ]]; then model=series_x; fi
        export WINEPREFIX="$HOME/windows" WINEDEBUG=-all WINEDLLOVERRIDES='mscoree,mshtml='
        command=(wine /opt/xv/xvboot.exe exec "Z:\\rom\\${rom##*/}" --no-config
                 --console "$model" --fullscreen borderless --backend vulkan)
        ;;
    *)
        echo "Game format unsupported by this image" >&2
        exit 64
        ;;
esac
exec gamescope -W "${GAMESCOPE_WIDTH:-1920}" -H "${GAMESCOPE_HEIGHT:-1080}" \
    -r "${GAMESCOPE_REFRESH:-60}" -- "${command[@]}"
