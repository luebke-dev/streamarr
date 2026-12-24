#!/bin/sh
# The normal GoW entrypoint stays PID 1. No login, network service or token
# is required by the inventory reader. Direct game profiles need no watcher.
set -eu
if [ -n "${STREAMARR_LAUNCHER:-}" ] && [ -d /run/streamarr-launcher ]; then
    /usr/bin/env -i PATH=/usr/bin:/bin STREAMARR_LAUNCHER="$STREAMARR_LAUNCHER" \
        /usr/bin/python3 -I -B -S /opt/streamarr/agent.pyz "$(cat /opt/streamarr/runtime)" </dev/null &
fi
exec /entrypoint.sh "$@"
