#!/usr/bin/env bash
# Run after replacing screenshots. Keep the original JPEGs for full-screen views.
set -euo pipefail
cd "$(dirname "$0")/docs/assets/screenshots"
mkdir -p previews
encode() {
  cwebp -quiet -m 6 -q "$3" -resize "$2" 0 "$1.jpg" -o "previews/$1-$2.webp"
}
large=(audio rdr-android-touch rdr-android-pip player player-intro player-outro books epub music music-player)
for image in home party movie series reader games "${large[@]}"; do
  encode "$image" 800 83
  if [[ $image != home && $image != party ]]; then
    encode "$image" 320 75
  fi
done
encode desktop-home 800 83
encode player-gamepad 800 83
for image in couch-local couch-split couch-phone; do
  encode "$image" 800 90
done
for image in phone music-mobile music-player-mobile music-queue-mobile; do
  encode "$image" 320 83
done
encode paired-session 320 83
cwebp -quiet -m 6 -q 88 paired-session.jpg -o previews/paired-session-800.webp
for image in "${large[@]}"; do
  encode "$image" 1600 83
done
