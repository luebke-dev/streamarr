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

# The headless image has no NVIDIA ICD manifest. Use only the EGL driver
# injected for this job on the GPU selected by the runtime.
if [[ ",${NVIDIA_DRIVER_CAPABILITIES:-}," == *,graphics,* ]]; then
    export VK_DRIVER_FILES=/tmp/streamarr-nvidia.json
    printf '%s\n' '{"file_format_version":"1.0.0","ICD":{"api_version":"1.4.0","library_path":"libEGL_nvidia.so.0"}}' >"$VK_DRIVER_FILES"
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
    ffprobe|ffmpeg|fpcalc|optimize) ;;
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
# Sample four parts of long videos with the exact codec, quality, scale and
# track selection of the final job. Stream the samples into a byte counter,
# even high bitrate inputs should never exhaust the worker's small tmpfs.
estimate_savings() {
    local duration pos i bytes total=0 mux=matroska
    local -a opts=("$@")
    duration=$(ffprobe -v error -protocol_whitelist file -show_entries format=duration \
        -of default=nw=1:nk=1 /tmp/streamarr-input) || return 1
    duration=${duration%%.*}
    [[ "$duration" =~ ^[0-9]{1,6}$ ]] || return 1
    if ((duration < 90)); then return 0; fi
    unset 'opts[-1]'
    if [[ "$output" == *.mp4 ]]; then
        mux=mp4
        # The byte counter is a non-seekable output.
        [[ "${opts[-1]}" == +faststart ]] || return 1
        opts[-1]=+frag_keyframe+empty_moov
    fi
    for i in "${!opts[@]}"; do
        if [[ "${opts[i]}" == -i ]]; then break; fi
    done
    [[ "${opts[i]}" == -i ]] || return 1
    for pos in 12 37 62 87; do
        bytes=$(encode "${opts[@]:0:i}" -ss "$((duration * pos / 100))" \
            "${opts[i]}" "${opts[i+1]}" -t 6 "${opts[@]:i+2}" -f "$mux" pipe:1 | wc -c) || return 1
        ((bytes > 0)) || return 1
        total=$((total + bytes))
    done
    estimate=$((100 - (total * duration * 100 + 24 * size - 1) / (24 * size)))
}
if [[ "$tool" == optimize ]]; then
    # A validated recipe owns an unpredictable, exclusive path in /temp.
    # A failed encode or decode must never produce an acceptance report.
    minimum=$1
    shift
    [[ "$minimum" =~ ^[0-9]{1,2}$ ]]
    output="${!#}"
    [[ "$output" =~ ^/temp/\.opt-[[:xdigit:]]{32}\.(mkv|mp4)$ ]]
    [[ -n "$witness" && "$capture" == log && ! -e "$output" && ! -L "$output" ]]
    size=$(stat -Lc %s /tmp/streamarr-input)
    ((size > 0))
    tool=ffmpeg
    estimate=100
    if ((minimum > 0)); then
        estimate_savings "$@" 2>&3 || exit 1
        if ((estimate < minimum)); then
            set -C
            printf '{"skipped":"low_savings","estimated_percent":%d}\n' "$estimate" > "$output.json"
            exit 0
        fi
    fi
    (
        # Bound failed attempts even if a poorly compressible video grows.
        ulimit -f "$((size/1024 + 8192))"
        encode "$@" || exit 1
        [[ -s "$output" && ! -L "$output" ]] || exit 1
        encode -nostdin -hide_banner -v error -xerror -threads 2 -protocol_whitelist file \
            -i "$output" -map 0:V:0 -map '0:a?' -f null -
    ) 2>&1 >/dev/null | tail -c 16384 >&3
    coordinator_alive 0
    set -C
    ulimit -f 8192
    ffprobe -v error -print_format json -show_format -show_streams -show_chapters \
        -protocol_whitelist file -i "$output" > "$output.json"
    exit 0
fi
case "$capture" in
    log) encode "$@" 2>&1 >/dev/null | tail -c 16384 >&3 ;;
    stdout) ulimit -f 8193; exec "$tool" "$@" >&3 2>/dev/null ;;
    stderr) ulimit -f 8193; exec "$tool" "$@" 2>&3 >/dev/null ;;
    *) exit 64 ;;
esac
