#!/usr/bin/env bash
# Run after replacing screenshots. Keep the original JPEGs for full-screen views.
set -euo pipefail
cd "$(dirname "$0")/docs/assets/screenshots"
mkdir -p previews
encode() {
  cwebp -quiet -m 6 -q "$3" -resize "$2" 0 "$1.jpg" -o "previews/$1-$2.webp"
}
for image in home party movie series audio reader games rdr-android-pip rdr-android-touch; do
  encode "$image" 800 83
  if [[ $image != home && $image != party ]]; then
    encode "$image" 320 75
  fi
done
encode phone 320 83
encode rdr-android-pip 1600 83
cwebp -quiet -m 6 -q 83 -resize 800 0 ../../../../frontend/demo/art/sintel.webp -o previews/sintel-800.webp
