# Static guest library

The Pages workflow publishes the Quasar SPA at `/demo/` with hash routing.
It replaces HTTP responses with an in-memory guest adapter and skips server boot
modules. Only known sample titles are playable. Guest favorites and progress
reset on reload and after 30 minutes idle. Video playback postpones that reset.

From `frontend/` on Linux with Node 22, Yarn classic, curl, unzip, jq and FFmpeg
with libx264, run the following commands. Allow about 2 GB of scratch space.

```sh
yarn install --frozen-lockfile
STREAMARR_DEMO=1 yarn build
demo/media.sh
cp demo/art/*.webp dist/demo/media/
python3 -m http.server 8800 --bind 127.0.0.1 --directory dist
```

Open <http://127.0.0.1:8800/demo/>. The credit and exit links target the parent
documentation site. [Film and artwork credits](../../docs/docs/assets/screenshots/credits.md#demo)
apply separately from the software license.
