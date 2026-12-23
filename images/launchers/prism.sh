#!/bin/sh
# Keep the data path and other arguments supplied by the upstream launcher.
set -eu
PATH=${PATH#/opt/streamarr/bin:}
export PATH
case "${STREAMARR_PRISM_INSTANCE:-}" in
    ""|[!a-zA-Z0-9]*|*[!a-zA-Z0-9_.\ -]*) ;;
    *) set -- "$@" --launch "$STREAMARR_PRISM_INSTANCE" ;;
esac
exec /opt/streamarr/prism "$@"
