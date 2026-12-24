---
description: Learn how the desktop shell embeds video playback and manages the native player lifecycle.
---

# Desktop playback and remote control

A desktop with an authenticated connection can receive `play_media` and `play_command` while the library is open. A remote start brings the window forward. The native video player reports its actual position and playback state over the device WebSocket. Confirm a change in state after sending a command.

1. Before authentication, the frontend reads the server URL and stable device ID from the Tauri shell. The shell prefers the native keyring for access and refresh credentials. See [desktop profiles](../user-guide/desktop.md#profiles) for the file fallback.
2. After login, `apps/client/src/platform/desktop/desktopConnection.js` registers measured codecs, containers and command capabilities at `/api/devices/me/{guid}/capabilities`.
3. `apps/client/src/boot/remoteControl.js` routes playback commands to the appropriate player. The desktop advertises play, pause, resume, stop, seek, volume, next, previous and skip commands. Actual availability depends on the active media and queue.
4. A music start can include a list of tracks and a start position. The desktop still advertises `supports_play_queue: false` for remote queue management. Native mute is absent from the advertised commands.

`--background` hides the main window at startup. A subsequent normal launch or remote start shows it. A launcher with its own host-side URI handler can set `STREAMARR_EXTERNAL_DESKTOP_HANDLER=1` to preserve that handler.

## Embedded Linux build

The Linux configuration enables `libmpv` and `gamestream`. Use `apps/client/src-tauri/scripts/build-embedded-linux.sh` to build the Quasar assets and a release binary with `custom-protocol`. That feature selects packaged web assets instead of the development URL.

Video uses an EGL/GLES Wayland subsurface in the Streamarr window. The render worker owns EGL and `mpv_render_*`. The control worker applies options, handles events and stops playback. A stop completes before the renderer frees the context on its creator thread. Both workers use a thread-local C numeric locale for decimal resume and seek values. The RGBA8 surface uses SDR tone mapping.

## Test a local clip

`embedded-check` plays a generated clip without signing in, accessing the keyring or registering a device. It exercises two complete
play/pause/resume/seek/resize/stop cycles. `STREAMARR_RENDER_DIAGNOSTICS=1` also
reports whether the rendered framebuffer has varied RGB data. It saves no images
unless an explicit `STREAMARR_RENDER_FRAME_PATH` is supplied for the isolated test.
`STREAMARR_CHECK_RESPONSE` may point at a private saved direct-play response to
exercise HTTPS media with `STREAMARR_CHECK_SERVER` set to the server URL. `STREAMARR_CHECK_START` sets its resume position.
No credentials or stream URL are printed. Property observers use native numeric
and boolean formats, independent of GTK/MPV locale.
Use a private test machine with FFmpeg and libmpv. Run this from `apps/client/src-tauri`. The diagnostic reads a fixed file in `/tmp`. Check that the name is free before generating the clip.

```sh
ffmpeg -f lavfi -i testsrc2=size=960x540:rate=30 \
  -f lavfi -i sine=frequency=220:sample_rate=48000 -t 30 \
  -c:v mpeg4 -q:v 5 -c:a aac -n /tmp/streamarr-embedded-check.mkv
cargo run --locked --release --features libmpv --bin embedded-check
```

The diagnostic mutes its audio output. Verify real audio separately with existing
media before replacing the installed binary.

## Verify remote playback

Use a second signed-in device on the same account. Start a title remotely and try pause, resume, seek and stop. Check `GET /api/devices/by-id/{device_id}/session` for actual playback state. Test with both a film and a music queue. See [device controls](../user-guide/devices.md#remote-control) for the UI.
