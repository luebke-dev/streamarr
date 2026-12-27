#!/usr/bin/env bash
# Retry just the download step. A lost mirror connection must not download
# hundreds of megabytes again or repeat package installation hooks.
set -euo pipefail
for attempt in 1 2 3; do
    if pacman -Sw --noconfirm --needed "$@"; then
        pacman -S --noconfirm --needed "$@"
        pacman -Scc --noconfirm
        exit 0
    fi
    if (( attempt == 3 )); then exit 1; fi
done
