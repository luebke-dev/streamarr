#!/bin/sh
# Run inside a fresh, disposable backend. Refuse existing movie directories.
set -eu
cd /library/movies
mkdir "Motion Study (2025)" "Damaged Clip (2025)"
ffmpeg -nostdin -loglevel error -n \
  -f lavfi -i testsrc2=size=320x180:rate=12 \
  -f lavfi -i anullsrc=r=48000:cl=stereo -t 63 \
  -c:v libvpx-vp9 -threads 2 -deadline realtime -cpu-used 8 -b:v 160k \
  -c:a libopus -b:a 32k 'Motion Study (2025)/Motion Study (2025).webm'
printf 'Not a video\n' > 'Damaged Clip (2025)/Damaged Clip (2025).webm'
