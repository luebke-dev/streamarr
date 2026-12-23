#!/bin/sh
# The normal GoW entrypoint stays PID 1. No login, network service or token
# is required by the inventory reader. Direct game profiles need no watcher.
set -eu
launcher=$(cat /opt/streamarr/launcher)
if [ "${STREAMARR_LAUNCHER:-}" = "$launcher" ] && [ -d /run/streamarr-launcher ]; then
    /usr/bin/env -i PATH=/usr/bin:/bin STREAMARR_LAUNCHER="$launcher" \
        /usr/bin/python3 -I -B -S /opt/streamarr/agent.pyz </dev/null &
fi
exec /entrypoint.sh "$@"
