# Local desktop receiver for Dolores

The desktop can receive `play_media` and `play_command` while the library is open,
not only while a player is mounted. A remote start brings its window forward.
Native mpv pause/resume/stop/seek/volume commands are handled by the native player;
its real state is published on the device WebSocket (position changes at one-second
resolution). No successful playback is inferred from command delivery alone.

At startup, the frontend reads the server URL and stable device ID from the native
shell before authentication. This prevents `tauri://localhost` or an old browser
UUID being used for the WebSocket. After login, it advertises measured native
codecs and the implemented command set. Queue control and native mute are not
advertised. Access/refresh credentials remain in the existing native keyring.

`--background` hides the main window at startup; a subsequent normal launch or a
remote start shows it. A runtime-container launcher may set
`STREAMARR_EXTERNAL_DESKTOP_HANDLER=1` to keep its existing host-side URI handler
rather than registering a raw executable that cannot load host native libraries.

## Embedded Linux build

Linux desktop releases use `frontend/src-tauri/tauri.linux.conf.json`, which adds
`libmpv` alongside `gamestream`. Other platform configurations are unchanged.
The explicit build entry is `frontend/src-tauri/scripts/build-embedded-linux.sh`.
It builds the Quasar assets and the release binary with `custom-protocol`;
without that feature a binary still points at the development URL.

Video uses an EGL/GLES Wayland subsurface inside the existing Streamarr top-level.
The render worker exclusively owns EGL and `mpv_render_*`; the separate control
worker handles options, events, playback, and stop. A stop leaves rendering running
until the libmpv command completes, then frees the render context on its creator
thread. Both workers use a thread-local C numeric locale so GTK's German UI locale
cannot break decimal resume/seek values. Options are applied before rendering is started. Linux currently advertises
SDR tone mapping: this RGBA8 surface does not yet implement HDR color metadata.

`embedded-check` is an isolated diagnostic binary: a local generated clip only,
no server login, keyring access, or device registration. It exercises two complete
play/pause/resume/seek/resize/stop cycles. `STREAMARR_RENDER_DIAGNOSTICS=1` also
reports whether the rendered framebuffer has varied RGB data. It saves no images
unless an explicit `STREAMARR_RENDER_FRAME_PATH` is supplied for the isolated test.
`STREAMARR_CHECK_RESPONSE` may point at a private saved direct-play response to
exercise HTTPS media with `STREAMARR_CHECK_SERVER` set to the server URL. `STREAMARR_CHECK_START` sets its resume position.
No credentials or stream URL are printed. Property observers use native numeric
and boolean formats, independent of GTK/MPV locale.
Generate its clip inside the build environment using:

```sh
ffmpeg -f lavfi -i testsrc2=size=960x540:rate=30 \
  -f lavfi -i sine=frequency=220:sample_rate=48000 -t 30 \
  -c:v mpeg4 -q:v 5 -c:a aac -y /tmp/streamarr-embedded-check.mkv
cargo run --release --features libmpv --bin embedded-check
```

The diagnostic mutes its audio output. Verify real audio separately with existing
media before replacing the installed binary. Keep the previous
working binary as `~/.local/lib/streamarr/Streamarr.standard-backup`, save the current
media ID/position/play state, and restore that snapshot immediately if the candidate
does not produce confirmed progress within 20 seconds.

Validation covers remote starts from the library, native controls, malformed seek
values, owner checks, connection metadata, capability registration and web token
storage semantics. Real playback state must be verified separately through
`GET /api/devices/by-id/{device_id}/session`.
