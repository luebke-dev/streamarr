---
description: Test Android and desktop game streams, controller input, quality changes and reconnects.
---

# Streaming clients and recovery

Use a disposable game session for these checks. For the controls available to players, see [Games](../user-guide/games.md).
For server-side tests, see [GPU encoding](coordinator-encoding.md) and the [signaling API](coordinator-api.md).

## Adaptive Android streaming

Android selects a hardware decoder and sends an initial bitrate and supported
codecs when joining a session. Automatic mode uses TWCC feedback when the
NVENC or Vulkan Video host provides both `rtpgccbwe` (GStreamer Rust RTP plugin) and
`rtphdrexttwcc`. Without these plugins the client still adjusts bitrate and
frame rate from receiver statistics. Confirm negotiated feedback in the logs
with `TWCC answer: true` and look for a live GCC estimate in diagnostics.

The three playback modes set WebRTC playout delay hints. Immediate targets
zero extra buffering, Balanced requests one frame with a 10 ms minimum for
the upper bound, and Smooth requests 30–80 ms. At 90 FPS or higher the
first two modes shorten minimum decode spacing to 4 ms and bound the
low-delay queue to two frames in the bundled Android WebRTC SDK.
A mode change reconnects the peer while preserving the game. The EGL sample
measures submission to the renderer callback. It excludes physical scanout.
Receive-to-decode time includes jitter buffering and decoding.

### Adaptive quality

Android supports up to 120 FPS in each network profile. A higher capture
rate takes effect at the next game launch. With adaptation enabled, sustained
pressure first lowers high frame rates in steps from 120 to 90 to 60 FPS.
Further pressure can reduce encoder size to 80%, 67% and 50% before the
frame rate drops below 60. Recovery restores FPS first. Display size and
other peers remain unchanged. On battery, the adaptive cap is 90 FPS at
30% charge and 60 FPS at 20%. Moderate and severe thermal warnings apply
the same caps even while charging. The optional energy saver can lower the
limit to 30 FPS and 8 Mbit/s.

Visible Android picture-in-picture keeps the peer connected. When Android
hides the game completely, the app requests that the server keep it active
until the idle timeout. Returning to the app requests a new ticket for the
same game. A connection timeout or ICE failure preserves the codec order.

Android requests a separate unordered motion channel for sticks.
Release and final stick positions also travel over the reliable input channel.

### Measuring latency

Stream diagnostics show four separate timings. Capture measures compositor
rendering through GPU synchronization, excluding the frame-rate wait.
Encoder timing matches input and output buffers by segment running time and
includes encoder queuing. Each peer receives one-second averages through
the authenticated signalling socket. Network RTT is a round trip, while
decode time is measured locally per frame. These values cannot be added
to obtain input-to-display latency. Missing samples appear as a dash.

For a one-shot controller estimate, tap **Input → image** in Android stream
diagnostics, wait for a still scene, then move the right stick. A small
sample of the rendered texture is compared locally for up to 750 ms after
input. The test expires after ten seconds. It includes game response time
and sampling overhead. It excludes controller polling before dispatch and
physical scanout. Moving scenes and menu transitions can skew the result.

## Native desktop streaming

Build the Streamarr desktop client with the `gamestream` feature, SDL2 development
files and GStreamer 1.22 or later. The Cloud Gaming section in user settings
stores per-device video, audio, input and network preferences. Changes apply
to the next launch. Run `game-live-check` with `GAME_CODEC` set to `auto`,
`h264`, `hevc`, `av1` or `hevc444` to exercise a disposable session.

### Codecs and controllers

- Auto prefers HEVC above 4096 pixels when available. H.264 scales to fit.
  Preserve the `X-Streamarr-HEVC` header across the WebSocket proxy.
- AV1 requires `nvav1enc`, `av1parse` and `rtpav1pay` on the server.
  Install the GStreamer Rust RTP plugin on both systems. Check the client with
  `gst-inspect-1.0 rtpav1depay` and verify that an AV1 decoder is available.
  Linux packages may place `gst/libgstrsrtp.so` beside the desktop executable.
- HEVC 4:4:4 uses NVIDIA Main 4:4:4 encoding and software decoding with
  `avdec_h265`. It doubles the automatic bitrate within the 150 Mbit/s limit.
  This mode can be CPU-bound on ultrawide displays. Video output is SDR.
- With `COORDINATOR_VIRTUAL_PAD=1`, Coordinator needs access to uinput, the input
  device nodes and their udev metadata. Each PC session can request one to
  four Xbox-compatible pads. Only its virtual devices go to the game container.

## Group controller checks

Party playback control selects who can start a game. The API records the game owner separately from the party owner. It binds a fresh Coordinator session to the party and announces the change. Each device obtains its own ticket through the existing reconnect service after the API checks membership, game permission, library access and age restrictions.

A party guest joins as a spectator. A ticket without a controller field identifies an owner connection, and controller zero identifies a spectator. The party controller endpoint locks the party and membership, checks the session ID and forwards the authenticated actor's claim, release or handoff. Coordinator rewires the active input route under the session lock and releases held buttons. A guest taking controller 1 never receives owner credentials.

Coordinator maps guest input to the assigned pad before processing it. It rejects keyboard, mouse, clipboard and host controls on guest connections. Leaving the game releases the pad. Removing a member or closing the group invalidates the corresponding reservations and peers. A 10-second membership heartbeat renews connected seats. If the API becomes unreachable, a seat expires after 35 seconds without renewal.

### Couch Play

Local multiplayer uses the existing launch and input paths with two to four controllers. Independent screens launch fresh games sequentially. A temporary guest receives a random profile identifier and a disposable home. Personal seats use a short-lived Redis invitation bound to a specific game, seat and display. The player reviews it and approves from their own signed-in client. The display receives only a single-use viewer ticket for that game and its controller. Closing the display revokes that grant and leaves the personal session with its owner.

The Linux desktop client draws up to four WebRTC streams into one Wayland surface per display. The client computes normalized tiles per monitor and hands the entire assignment to the native renderer together. Multiple seats on a secondary display share one video-only GTK window. Closing the window returns all of its seats to the main grid. The existing peer, audio and input stay associated with the seat. The main window keeps all controls.

To test local split screen, start four independent sessions on one device. Use the 2 + 2 layout to move two to a second monitor. Check that each controller affects only its assigned game. Close the second window and check that all four players return to the grid without starting new sessions.

To check a build, start a local multiplayer title and join from a second account. Verify independent controller input and matching player numbers on both devices. Hold a direction on the second pad, then remove that member. The direction should return to neutral, the guest should disconnect and the host should keep playing. The API scenarios are in `apps/server/tests/api/test_party_games.py`. The Coordinator tests also check separate remote gamepad ports with loopback receivers.

## Desktop clipboard

With the Linux desktop client capturing input, focus a text field in the
game and use **Ctrl+V** to paste or **Ctrl+C** to copy selected text back.
The reliable WebRTC input channel carries up to 48 KiB of UTF-8 per request.
The desktop only accepts a matching copy response for two seconds. If the
game clipboard stays unchanged, the desktop keeps its current contents.
Devices sharing one game also share its clipboard. Pasted text may remain
available to applications in that game session.

This requires `wl-clipboard` in the Coordinator image and a nested Sway
display on the session's own `wayland-1` socket. Clients keep normal
key forwarding when the server does not advertise support.

## Connectivity and reconnects

The [guided gaming setup](../getting-started/installation.md#udp-ports-for-gaming) uses host networking and dynamic UDP ports. Docker ignores published ports in host mode.

For a **custom bridged Coordinator service** with gaming already enabled, set `LAN_IPV4` in the Compose environment to the host's private IPv4 address reachable by your clients. Use that address for both the advertised ICE candidate and the port mapping.

```yaml
services:
  coordinator:
    environment:
      COORDINATOR_LAN_IP: "${LAN_IPV4:?Set a private host IPv4 address}"
    ports:
      - "${LAN_IPV4:?Set a private host IPv4 address}:48100-48115:48100-48115/udp"
```

Allow UDP 48100–48115 from trusted client networks only. Coordinator configures the [local RTP range](https://gstreamer.freedesktop.org/documentation/webrtclib/gstwebrtcice.html) when a private `COORDINATOR_LAN_IP` is set. To move it, set `COORDINATOR_LAN_MIN_PORT` to a number from 1024 through 65520. Update both sides of the mapping and your firewall to cover that port and the next 15. Keep the range separate from TURN allocations. ICE retains STUN and TURN candidates.

For a reconnect check, use a disposable session and a join ticket. Set
`GAME_DROP_AFTER=5`, `GAME_SECONDS=15` and `GAME_KEEP_ACTIVE=1` on
`game-live-check`. This closes the first signaling connection and checks that
the frame counter advances after the interruption. The diagnostic reuses its
short-lived test ticket. The signed-in desktop app requests a new ticket
from Streamarr and uses **Join** when recovering an attached stream.

Production Compose does not bundle coturn. Configure [your own TURN server](../getting-started/installation.md#your-own-turn-server) or [the Link relay](../administration/link.md). One device can reserve multiple relay ports. Coordinator closes its libnice agent before stopping the pipeline. The desktop app uses the WebRTC close action on GStreamer 1.28 and later. Allocation lifetimes depend on your relay.

For a regression check, use a dedicated relay and repeat the join and
disconnect cycle more times than there are relay ports. Check that the
allocation count in the coturn logs returns to its initial value after the
last disconnect. Monitor `coordinator_ice_close_failures_total` for missing
ICE agents or release timeouts on the host. This counter does not measure
client allocations. A rising allocation count while no sessions are active
or `no available ports` in the coturn logs warrants investigation.

## Twitch broadcasting

Use **Settings → Cloud Gaming → Broadcast and session**. Follow the [broadcast guide](../user-guide/games.md#broadcast-a-game) for account linking, chat and optional ContentCreatorr integration. Protect the server secret and keep protocol trace logging off during broadcasts because traces may contain credentials.

For direct Twitch output, the server sends the game compositor and its PulseAudio monitor over RTMPS. Everything displayed inside the game container can be public. Companion media, local controls and chat are excluded. Ending the session stops this broadcast. Disconnecting the client can leave it on air until the applicable time limit. With ContentCreatorr, the studio chooses the public scene and may keep a fallback program on air.

The independent output uses H.264 at 1080p60 and 6 Mbps with stereo AAC at 160 kbps. It requires a spare encoder and adequate server upload bandwidth. The game server needs GStreamer with `rtmp2sink`, TLS support, `flvmux`, `voaacenc`, `aacparse`, `h264parse`, `videorate` and the session audio source. CUDA capture uses NVENC. System-memory capture can also use x264.
