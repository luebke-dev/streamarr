#!/usr/bin/env bash
# Build the static guest media independently of any Streamarr instance.
set -euo pipefail
cd "$(dirname "$0")"
out=${1:-../dist/demo/media}
mkdir -p "$out"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

encode() {
  local slug=$1 source=$2 bytes=$3
  local archive="$tmp/$slug.zip" entry
  curl --fail --location --retry 4 --silent --show-error --max-time 600 \
    "https://download.blender.org/$source" -o "$archive"
  test "$(stat -c%s "$archive")" = "$bytes"
  sha256sum "$archive"
  entry=$(unzip -Z1 "$archive" | grep -Ei '^[^/]+\.(mov|mkv|mp4)$')
  unzip -p "$archive" "$entry" > "$tmp/movie"
  ffmpeg -nostdin -loglevel error -y -i "$tmp/movie" -map 0:v:0 -map 0:a:0 \
    -vf 'scale=960:540:force_original_aspect_ratio=decrease:force_divisible_by=2' \
    -pix_fmt yuv420p -c:v libx264 -preset veryfast -crf 24 -threads 3 \
    -c:a aac -ac 2 -b:a 100k -movflags +faststart "$out/$slug.mp4"
  ffprobe -v error -show_entries format=duration -of csv=p=0 "$out/$slug.mp4" |
    jq -e --arg key "$slug" 'select(. > 10) | {($key): .}' >> "$tmp/lengths"
  rm "$archive" "$tmp/movie"
}

encode elephants-dream demo/movies/elephantsdream_teaser.mp4.zip 29793487
encode caminandes-2 demo/movies/caminandes_gran_dillama.mp4.zip 125632282
encode big-buck-bunny peach/bigbuckbunny_movies/big_buck_bunny_480p_h264.mov.zip 249230089
encode tears-of-steel demo/movies/tears-of-steel_teaser.mp4.zip 275193406
encode sintel durian/movies/Sintel.2010.720p.mkv.zip 681285470
jq -s add "$tmp/lengths" > "$out/durations.json"
cat "$out/durations.json"
