#!/usr/bin/env bash
# Generate fixtures with the same pinned worker as a fresh Coordinator install.
set -euo pipefail
primary=$(docker compose ps -q coordinator)
test -n "$primary"
library=$(docker inspect "$primary" --format '{{range .Mounts}}{{if eq .Destination "/library"}}{{.Source}}{{end}}{{end}}')
[[ $library == /*/library && -d $library/movies ]]
here=$(cd "$(dirname "$0")" && pwd)
image=$(awk -F '"' '/^const DEFAULT_IMAGE:/ {print $2}' "$here/../../services/coordinator/src/media/executor/mod.rs")
[[ $image =~ ^lscr.io/linuxserver/ffmpeg:[[:alnum:]._-]+@sha256:[a-f0-9]{64}$ ]]
docker run --network=none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --rm -i --user 1001:1001 \
  -v "$library/movies:/library/movies:rw,z" --entrypoint /bin/sh "$image" <<'SH'
set -eu
cd /library/movies
mkdir "Motion Study (2025)" "Damaged Clip (2025)"
ffmpeg -nostdin -loglevel error -n \
  -f lavfi -i testsrc2=size=320x180:rate=12 \
  -f lavfi -i anullsrc=r=48000:cl=stereo -t 63 \
  -c:v libvpx-vp9 -threads 2 -deadline realtime -cpu-used 8 -b:v 160k \
  -c:a libopus -b:a 32k 'Motion Study (2025)/Motion Study (2025).webm'
printf 'Not a video\n' > 'Damaged Clip (2025)/Damaged Clip (2025).webm'
SH
