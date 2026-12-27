#!/usr/bin/env bash
# Called inside the game display for both a managed store and a direct game.
set -euo pipefail
: "${WINEPREFIX:?Missing private Wine prefix}"
mkdir -p "$(dirname "$WINEPREFIX")"
if [[ ! -f "$WINEPREFIX/drive_c/windows/system32/kernel32.dll" ]]; then
    # An interrupted setup may already contain games or saves. Allow Wine
    # to complete it in place and stop if that fails.
    wineboot --init
    wineserver -w
    test -f "$WINEPREFIX/drive_c/windows/system32/kernel32.dll"
fi
if [[ ${STREAMARR_SKIP_DXVK:-0} != 1 ]]; then
    setup_dxvk install
fi
