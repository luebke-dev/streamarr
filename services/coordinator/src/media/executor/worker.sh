#!/bin/bash
# Embedded by the coordinator. Only a container runtime launches this script.
set -euo pipefail
id=$1 witness=$2 input=$3 inode=$4 capture=$5 tool=$6
shift 6
result=/temp/.runner-$id.result
test -f "$result"
exec 3<>"$result"
if [[ -z "$witness" ]]; then
    flock -sn 3
fi
test "$result" -ef /proc/self/fd/3

# Output::create keeps the per-job result open with a shared lock. Writers
# leave that lock to the coordinator so its death wakes even a remote job.
# A lock error, or getting the exclusive lock, means we must stop writing.
coordinator_alive() {
    local status=0
    flock -x -E 75 -w "$1" 3 || status=$?
    [[ $status == 75 ]]
}

if [[ -n "$witness" ]]; then
    # Hold the writer lease until the last frame. A delayed job must never
    # overwrite the output of a newer seek into the same playback session.
    exec 9<"$witness"
    flock -sn 9
    test "$witness" -ef /proc/self/fd/9
    read -r owner <&9
    test "$owner" = "$id"
    coordinator_alive 0
fi
if [[ -n "$input" ]]; then
    test -f "$input"
    exec 8<"$input"
    test "$(readlink /proc/self/fd/8)" = "$input"
    test "$(stat -Lc %i /proc/self/fd/8)" = "$inode"
    ln -s /proc/self/fd/8 /tmp/streamarr-input
fi

if [[ "$tool" == codecs ]]; then
    # All checks for a card share one short-lived worker and its private tmpfs.
    # No test frames are sent over the API or stored in the library.
    exec >&3 2>/dev/null
    selected=
    while (( $# )); do
        stage=$1 codec=$2 engine=$3 count=$4
        shift 4
        options=( "${@:1:count}" )
        shift "$count"
        sample=/tmp/$codec.frame
        case "$stage" in
            encode)
                [[ ! -s "$sample" ]] || continue
                [[ "$engine" == cpu || -z "$selected" || "$engine" == "$selected" ]] || continue
                if timeout -k 1 4 ffmpeg "${options[@]}" > "$sample" && [[ -s "$sample" ]]; then
                    if [[ "$engine" != cpu ]]; then
                        selected=$engine
                        echo "encode $codec $engine"
                    fi
                else
                    rm -f "$sample"
                fi
                ;;
            decode)
                [[ -s "$sample" ]] || continue
                if timeout -k 1 4 ffmpeg "${options[@]}" < "$sample" | grep -q '^[0-9]'; then
                    echo "decode $codec yes"
                else
                    echo "decode $codec no"
                fi
                ;;
            *) exit 64 ;;
        esac
    done
    exit 0
fi

case "$tool" in
    ffprobe|ffmpeg|fpcalc) ;;
    *) exit 64 ;;
esac
encode() {
    "$tool" "$@" &
    local pid=$!
    while kill -0 "$pid" 2>/dev/null; do
        if ! coordinator_alive 0.25; then
            # Do not let FFmpeg publish ENDLIST for a partial encode.
            kill -KILL "$pid" 2>/dev/null || true
            wait "$pid" || true
            return 1
        fi
    done
    wait "$pid"
}
case "$capture" in
    log) encode "$@" 2>&1 >/dev/null | tail -c 16384 >&3 ;;
    stdout) ulimit -f 8193; exec "$tool" "$@" >&3 2>/dev/null ;;
    stderr) ulimit -f 8193; exec "$tool" "$@" 2>&3 >/dev/null ;;
    *) exit 64 ;;
esac
