# Lightrays

WebRTC desktop streaming server written in Rust. Lightrays streams a virtual Wayland compositor through GStreamer using VA-API, NVENC or experimental Vulkan Video. It can launch games as Docker containers or Kubernetes pods. [Games on Whales](https://games-on-whales.github.io/) images are supported. See [server setup](../../docs/docs/administration/game-streaming.md) and [player controls](../../docs/docs/user-guide/games.md).

## Media service

Streamarr Compose includes one Lightrays host. With `LIGHTRAYS_MEDIA_ENABLED=1`
it serves authorized byte ranges, runs FFmpeg and FFprobe, and extracts
Chromaprint fingerprints. Media-only installations use
`LIGHTRAYS_GAME_CONTAINERS=0` and need no Docker socket. Keep the API
private. Use a separate signing key per host. The [host guide](../../docs/docs/administration/lightrays.md)
covers mounts, GPU detection, host roles and optional Docker isolation.

## Features

- **WebRTC streaming** with H.264, HEVC and optional AV1 encoding
- **Virtual Wayland compositor** (Smithay-based `gst-wayland-display`)
- **Game runtimes** for Docker via bollard and Kubernetes with a session namespace
- **Keyboard, mouse & pointer lock** input forwarding over WebRTC data channels
- **PulseAudio** per-session audio sinks
- **Ultra-wide support** — automatic H.265 fallback for resolutions wider than 4096px

## Desktop clipboard

With the Linux desktop client capturing input, focus a text field in the
game and use **Ctrl+V** to paste or **Ctrl+C** to copy selected text back.
The reliable WebRTC input channel carries up to 48 KiB of UTF-8 per request.
The desktop only accepts a matching copy response for two seconds. If the
game clipboard stays unchanged, the desktop keeps its current contents.
Devices sharing one game also share its clipboard. Pasted text may remain
available to applications in that game session.

This requires `wl-clipboard` in the Lightrays image and a nested Sway
display on the session's own `wayland-1` socket. Clients keep normal
key forwarding when the server does not advertise support.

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

On NVIDIA hosts, make the driver-compatible NVRTC library and its matching
builtins available to the container. Check `gst-inspect-1.0 cudaconvertscale`
inside the running container. With CUDA support, Lightrays uploads RGBx once
per peer and keeps scaled NV12 frames in GPU memory through NVENC.
Set `LIGHTRAYS_DISABLE_CUDA_CONVERT=1` to use CPU conversion for comparison.
System-memory capture is the default. To use native CUDA capture, build
with the GStreamer CUDA development library (build argument
`GST_WAYLAND_CUDA=1` requires it, `auto` detects it, `0` disables it).
Use `LIGHTRAYS_CUDA_DEVICE=0` for the first visible NVIDIA GPU after running
`sh docker/check-dmabuf.sh /dev/dri/renderD129 CUDA` in an isolated container
with the same driver and devices. Substitute the host render node. For a
different GPU also set `CUDA_DEVICE_ID` in the test. The native path skips
GStreamer GL upload and shares BGRA CUDA buffers across peers. The pinned
compositor copies EGL data into device memory once and each encoder converts
to its own output format. Regular video frames stay on the GPU. Session
previews still require a CPU readback. Unset `LIGHTRAYS_CUDA_DEVICE` to
return to the configured DMA-BUF or system-memory path.

For 8-bit 4:2:0 streams, test the direct CUDA array path with
`sh docker/check-dmabuf.sh /dev/dri/renderD129 NV12` and set
`LIGHTRAYS_CUDA_NV12=1` alongside `LIGHTRAYS_CUDA_DEVICE=0` if it passes.
This requires a compatible EGL array and NVRTC at runtime. One kernel reads
the compositor texture and writes shared BT.709 NV12 buffers. This skips
the BGRA staging copy. Peers requesting another size still need scaling.
Odd dimensions and older plugins use BGRA. Leave this option off for 4:4:4.
Unset it to revert after a driver or NVRTC failure.

For the GL alternative, on an NVIDIA host with EGL, GStreamer
GL and CUDA interop, opt into shared DMA-BUF capture with
`LIGHTRAYS_DMABUF=1`, `GST_GL_WINDOW=surfaceless`, `GST_GL_PLATFORM=egl`
and `GST_GL_API=opengl`. The compositor imports DMA-BUF into GL and converts
to BGRA before uploading to CUDA. This avoids a CPU round trip for video.
GPU texture conversion still takes place. Check actual game imagery before
enabling this configuration permanently. Unset `LIGHTRAYS_DMABUF` to revert.

Run `sh docker/check-dmabuf.sh /dev/dri/renderD129` in a disposable container
with the same GPU devices and driver mounted, substituting your render node.
The test draws SMPTE bars on a temporary Wayland output and checks pixel
values after CUDA conversion. Passing `RGBA` as a second argument reproduces
the previous path for comparison. On our RTX 5090 the AB24 texture passed
through GL without conversion and produced corrupt video despite successful
caps negotiation. BGRA forces GL to materialize the converted texture.
This is separate from the [Wolf fourcc fix](https://github.com/games-on-whales/wolf/pull/425),
already included in the pinned compositor revision.

### Vulkan Video

Enable **Prefer Vulkan Video (experimental)** in **Admin → Lightrays → Game launch defaults**. This changes capture and encoding for new games. Games can still use their own graphics API. Existing installations retain their capture settings by default.

The runner needs access to a render node, a working Vulkan ICD for that GPU and a driver with Vulkan Video encode support. For NVIDIA containers, make the graphics and video driver libraries and the vendor ICD available via the NVIDIA runtime. Check `gst-inspect-1.0 vulkandownload` and the Vulkan encoder factories inside the container. A software Vulkan device alone is insufficient.

Lightrays probes H.264, HEVC and AV1 by encoding frames at launch. It also checks readback for previews. A failed initialization retries the existing capture path before the game starts. Inspect the active session’s `capture` field or the runner log to check which path was selected.

One receiver at the original size can send NV12 images from the compositor to the encoder on the same Vulkan device without a round trip through system memory. This path supports 8-bit SDR, dynamic bitrate and frame pacing. It uses a fixed frame size. An explicit size change rebuilds the receiving pipeline with scaling. Additional and scaled receivers, unsupported codec combinations and broadcasts share one CPU readback per frame. Previews request a readback only when needed. Vulkan AV1 uses a single tile with a maximum width of 4096 pixels. For wider output, use HEVC or another encoder.

Build both the runner and its plugins with `docker build -f docker/Containerfile .` from this directory. Use `--target gst-wl-builder` for the plugins alone. The build pins the compositor revision and applies its GStreamer patch series to the Vulkan library and plugin. The local patches in `docker/build-wayland.sh` cover initial window size, pacing, timing, CUDA NV12 and Vulkan image readback.

To check an isolated GPU runner, use the test binary built with `cargo test --locked --no-run` inside a disposable container with the same plugins, `gst-launch-1.0`, video decoders and an empty runtime directory. Substitute the host render node. The test uses a synthetic Wayland client and loops RTP back through a decoder. It starts no game and needs no network access.

```sh
export XDG_RUNTIME_DIR="$(mktemp -d /tmp/lightrays-qa.XXXXXX)"
export LIGHTRAYS_RENDER_NODE=/dev/dri/renderD128
TEST_VULKAN=1 TEST_CODEC=hevc TEST_WIDTH=2560 TEST_HEIGHT=1440 TEST_FPS=120 \
  ./check-runner --exact pipeline::hardware::synthetic_session --ignored --nocapture
```

For each run, create a fresh runtime directory and check the reported encoder name.

| Test | Options |
| --- | --- |
| Configured baseline | `TEST_VULKAN=0` |
| Repeated launches | `TEST_CYCLES=3` |
| Two simultaneous games on the same GPU, one using each path | `TEST_OVERLAP=1` |
| Local H.264/AAC broadcast | `TEST_BROADCAST=1` |
| A Vulkan display with AV1 beyond the single-tile width, on a host with NVENC AV1 | `TEST_VULKAN=1 TEST_CODEC=av1 TEST_WIDTH=5120 TEST_HEIGHT=1440 TEST_EXPECT_TRANSFER=1` |
| Recovery if a registered Vulkan driver is missing | `TEST_VULKAN=1 TEST_FALLBACK=1 VK_DRIVER_FILES=/tmp/no-such-driver.json GST_REGISTRY_UPDATE=no` |

For a throughput comparison, set `TEST_SAMPLES=360` on both runs. That mode measures encoded output after warm-up and skips decoding and secondary viewers. Repeat the runs at the same size, codec, frame rate and GPU load. These measurements cover the runner up to encoder output. Network and display latency require a separate client test.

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

For Docker bridge deployments only, set `LIGHTRAYS_LAN_IP` to the private IPv4
address of the Docker host. Publish UDP 48100–48115 one-to-one on that address
and allow the range from trusted client networks. For example, use
`192.168.1.10:48100-48115:48100-48115/udp` under Compose `ports`.
Keep these ports separate from TURN allocations. ICE retains relay candidates
when direct connectivity fails. Host networking needs no port mapping.

Example Compose override for a host with CUDA 12.9. Set `NVRTC_LIB_DIR`
to the directory containing both libraries. Match the builtins filename
to your installed toolkit and use a driver compatible with that toolkit.

```yaml
services:
  lightrays:
    volumes:
      - ${NVRTC_LIB_DIR}/libnvrtc.so.12:/usr/local/lib/nvrtc/libnvrtc.so:ro
      - ${NVRTC_LIB_DIR}/libnvrtc-builtins.so.12.9:/usr/local/lib/nvrtc/libnvrtc-builtins.so.12.9:ro
    environment:
      LD_LIBRARY_PATH: /usr/local/lib/nvrtc:/usr/local/nvidia/lib:/usr/local/nvidia/lib64
```

## Native desktop streaming

Build the Streamarr desktop client with the `gamestream` feature, SDL2 development
files and GStreamer 1.22 or later. The Cloud Gaming section in user settings
stores per-device video, audio, input and network preferences. Changes apply
to the next launch. Run `game-live-check` with `GAME_CODEC` set to `auto`,
`h264`, `hevc`, `av1` or `hevc444` to exercise a disposable session.

For a reconnect check, use a disposable session and a join ticket. Set
`GAME_DROP_AFTER=5`, `GAME_SECONDS=15` and `GAME_KEEP_ACTIVE=1` on
`game-live-check`. This closes the first signaling connection and checks that
the frame counter advances after the interruption. The diagnostic reuses its
short-lived test ticket. The signed-in desktop app requests a new ticket
from Streamarr and uses **Join** when recovering an attached stream.

Production Compose does not bundle coturn. Configure [your own TURN server](../../docs/docs/getting-started/installation.md#your-own-turn-server) or [the Link relay](../../docs/docs/administration/link.md). One device can reserve multiple relay ports. Lightrays closes its libnice agent before stopping the pipeline. The desktop app uses the WebRTC close action on GStreamer 1.28 and later. Allocation lifetimes depend on your relay.

For a regression check, use a dedicated relay and repeat the join and
disconnect cycle more times than there are relay ports. Check that the
allocation count in the coturn logs returns to its initial value after the
last disconnect. Monitor `lightrays_ice_close_failures_total` for missing
ICE agents or release timeouts on the host. This counter does not measure
client allocations. A rising allocation count while no sessions are active
or `no available ports` in the coturn logs warrants investigation.

- Auto prefers HEVC above 4096 pixels when available. H.264 scales to fit.
  Preserve the `X-Streamarr-HEVC` header across the WebSocket proxy.
- AV1 requires `nvav1enc`, `av1parse` and `rtpav1pay` on the server.
  Install the GStreamer Rust RTP plugin on both systems. Check the client with
  `gst-inspect-1.0 rtpav1depay` and verify that an AV1 decoder is available.
  Linux packages may place `gst/libgstrsrtp.so` beside the desktop executable.
- HEVC 4:4:4 uses NVIDIA Main 4:4:4 encoding and software decoding with
  `avdec_h265`. It doubles the automatic bitrate within the 150 Mbit/s limit.
  This mode can be CPU-bound on ultrawide displays. Video output is SDR.
- With `LIGHTRAYS_VIRTUAL_PAD=1`, Lightrays needs access to uinput, the input
  device nodes and their udev metadata. Each PC session can request one to
  four Xbox-compatible pads. Only its virtual devices go to the game container.
- `LIGHTRAYS_LOCAL_APPS` points to an optional, operator-managed read-only
  JSON object keyed by the part of the application ID after the owner prefix.
  For game-scoped runtimes this is the media ID. For a user-scoped runtime it
  is the profile name with characters outside `[a-zA-Z0-9._-]` removed.
  Use a unique ASCII profile name so two collections cannot collide.
  Each entry supplies `owner`, `image`, `home`, `binds` and a profile lock
  `group`. Treat this file as privileged
  host configuration and keep private manifests out of source control.

### Multiple games in one launcher

Create one custom game runtime for the collection, for example
`local-trilogy`, with state scope **Per user**. In the operator's manifest
use the single key `local-trilogy` for the launcher, including the owner's
ID, the matching runtime image, a private home, the required binds and a
lock group shared by the collection. A private entry only authorizes its
configured owner.

Assign that runtime to each game's streaming settings. Leave the launch
target empty for a shared menu. If the launcher supports selecting a title,
provide a distinct target for each game and use the runtime's `{app_ref}`
placeholder in the appropriate environment variable. The launcher must
interpret that variable. Choosing a runtime alone cannot select a chapter.

The session keeps the selected game's media ID. The launcher uses the
same per-user application ID across the collection. Keep the profile name
stable because renaming it changes that ID.

## Twitch broadcasting

Use **Settings → Cloud Gaming → Broadcast and session**. Follow the [broadcast guide](../../docs/docs/user-guide/games.md#broadcast-a-game) for account linking, chat and optional ContentCreatorr integration. Protect the server secret and keep protocol trace logging off during broadcasts because traces may contain credentials.

For direct Twitch output, the server sends the game compositor and its PulseAudio monitor over RTMPS. Everything displayed inside the game container can be public. Companion media, local controls and chat are excluded. Ending the session stops this broadcast. Disconnecting the client can leave it on air until the applicable time limit. With ContentCreatorr, the studio chooses the public scene and may keep a fallback program on air.

The independent output uses H.264 at 1080p60 and 6 Mbps with stereo AAC at 160 kbps. It requires a spare encoder and adequate server upload bandwidth. The game server needs GStreamer with `rtmp2sink`, TLS support, `flvmux`, `voaacenc`, `aacparse`, `h264parse`, `videorate` and the session audio source. CUDA capture uses NVENC. System-memory capture can also use x264.

## Quick Start

For a normal Streamarr server, use the [gaming override](../../docs/docs/getting-started/installation.md#game-containers) in the production Compose stack. It reads a generated service key and uses port 8009 for the management API by default. Keep the host paths absolute. Enable and configure games in [Administration](../../docs/docs/administration/game-streaming.md).

For standalone service development, work from `services/lightrays/docker`. Combine the base file with **one** override. Check the mounts, host networking, capabilities, Docker socket and device access in the rendered configuration first. The development override disables authentication and grants callers administrative access. Use it only on an isolated test host.

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml config -q
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

For the production override, supply a persistent `LIGHTRAYS_JWT_SECRET` shared with the trusted backend and restrict `LIGHTRAYS_CORS_ORIGINS` to your client origins. Keep both out of version control.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

The standalone service provides an API. Check `GET /health` and `GET /ready` on its configured API port, then use a Streamarr client to play. A source bind mount alone does not recompile the server.

## Configuration

Open **Administration → Lightrays → Network and server limits** in Streamarr to manage the default game image, compositor, WebRTC servers, session limits and timers while Lightrays is running. See [relay setup and upgrades](../../docs/docs/getting-started/installation.md#your-own-turn-server). The admin API returns a flag indicating whether a TURN password exists. WebRTC clients receive credentials to use the relay.

Keep `LIGHTRAYS_STATE_DIR` writable and persistent. The first save creates `runner-settings.json` with mode `0600`. Treat it as a secret. Saving checks the configuration revision to prevent concurrent overwrites. Reload the form if another administrator saved first.

The table lists standalone defaults. Compose and Helm may override them. After the first save, the settings file takes precedence for fields in the admin form. See the [Helm notes](../../deployment/helm/streamarr/README.md#optional-services) for Kubernetes session placement.

| Variable | Default | Description |
|---|---|---|
| `LIGHTRAYS_HOSTNAME` | `Lightrays` | Server hostname |
| `LIGHTRAYS_API_BIND_ADDR` | `0.0.0.0` | Management API bind address |
| `LIGHTRAYS_API_PORT` | `8080` | API listen port |
| `LIGHTRAYS_STREAMING_BIND_ADDR` | `0.0.0.0` | WebSocket streaming bind address |
| `LIGHTRAYS_STREAMING_PORT` | `8081` | Dedicated WebSocket listen port |
| `LIGHTRAYS_METRICS_BIND_ADDR` | `127.0.0.1` | Metrics bind address (localhost-only by default) |
| `LIGHTRAYS_METRICS_PORT` | `9090` | Prometheus metrics listen port |
| `LIGHTRAYS_STUN_SERVER` | `stun://stun.l.google.com:19302` | STUN server for WebRTC ICE |
| `LIGHTRAYS_TURN_SERVER` | *(empty)* | Your own TURN endpoint, e.g. `relay.example.org:3478`. [Setup](../../docs/docs/getting-started/installation.md#your-own-turn-server) |
| `LIGHTRAYS_TURN_USERNAME` | *(empty)* | TURN credentials |
| `LIGHTRAYS_TURN_PASSWORD` | *(empty)* | TURN credentials |
| `LIGHTRAYS_CORS_ORIGINS` | `*` | Comma-separated allowed CORS origins |
| `LIGHTRAYS_RUNTIME` | `docker` | Runtime backend, `docker` or `kubernetes` |
| `LIGHTRAYS_DOCKER_SOCKET` | `/var/run/docker.sock` | Docker socket path |
| `LIGHTRAYS_STATE_DIR` | `/etc/lightrays` | Persistent state directory |
| `LIGHTRAYS_GOW_IMAGE` | `ghcr.io/games-on-whales/steam:edge` | Image used by the built-in `gow-steam` runtime profile |
| `LIGHTRAYS_GOW_COMPOSITOR` | `gamescope` | Default compositor for new sessions (`gamescope` or `sway`) |
| `LIGHTRAYS_JWT_SECRET` | *(empty)* | HS256 secret for JWT verification (required unless explicitly disabled) |
| `LIGHTRAYS_AUTH_DISABLED` | `false` | Must be `true` to start without `LIGHTRAYS_JWT_SECRET` |
| `LIGHTRAYS_MAX_SESSIONS` | `0` | Host session cap (0 = unlimited) |
| `LIGHTRAYS_MAX_SESSIONS_PER_USER` | `0` | Per-user host session cap (0 = unlimited) |
| `LIGHTRAYS_SESSION_TIMEOUT_SECS` | `3600` | Idle-based session timeout (0 = disabled) |
| `LIGHTRAYS_RECONNECT_GRACE_SECS` | `3600` | Time to reconnect after the last device disconnects. Explicit parking uses the session timeout. |
| `LIGHTRAYS_TWITCH_GRACE_SECS` | `3600` | Maximum time a public broadcast continues without any connected player, including parked games. Set to 0 to stop immediately. Ending the game always stops Twitch. |
| `LIGHTRAYS_WS_TICKET_TTL_SECS` | `120` | Short-lived WebSocket ticket lifetime |
| `LIGHTRAYS_DUMP_CONTAINER_LOGS` | `false` | Dump container log tails on early exit (verbose; off by default) |
| `RUST_LOG` | `info` | Log level |

### Stuck keys in Games on Whales sessions using Sway

When the nested Sway compositor has one virtual keyboard, grouping can leave
individual keys stuck across reconnects. If movement stops even though the
input channel receives both press and release events, add this line to the
host configuration mounted at `/cfg/sway/config` in the game container.

```sway
seat seat0 keyboard_grouping none
```

The Games on Whales launcher copies that file into the game user's home at
startup. To apply the same change to a running session without restarting the
game, run the following inside the game container as the game user.

```sh
swaymsg -s /tmp/sockets/sway.socket seat seat0 keyboard_grouping none
```

Check that each direction works independently and that releasing the key
stops movement. This setting affects the entire virtual keyboard.

## Authentication

When `LIGHTRAYS_JWT_SECRET` is set, management calls and session signaling require a valid HS256 token. Health and readiness probes have separate handlers. Keep the management and metrics listeners private.

- **HTTP endpoints** (`/api/launch`, `/api/stop`, `/api/stats/:session_id`):
  `Authorization: Bearer <jwt>` is required. The token's `sub` claim binds
  the resulting session to the principal. `/api/stop` and
  `/api/stats/:session_id` are restricted to the owning subject or callers
  holding the `lightrays:admin` scope.
- **WebSocket** (`/api/lightrays-ws/:session_id`): browsers connect with
  `["lightrays", ws_ticket]` as the `Sec-WebSocket-Protocol` value. The
  ticket comes from the launch response, is scoped to `lightrays:ws`,
  bound to the `session_id`, and lives for the configured WebSocket ticket
  lifetime. Query-string `?token=` is rejected.
- **Disabling auth**: set `LIGHTRAYS_AUTH_DISABLED=true` to start without
  a secret. All callers are then treated as anonymous admins. This is
  intended for local development and clearly logged at startup.

## Observability

Prometheus metrics are exposed on `LIGHTRAYS_METRICS_BIND_ADDR:LIGHTRAYS_METRICS_PORT`
(localhost-only by default).

| Metric | Type | Notes |
|---|---|---|
| `lightrays_sessions_active` | gauge | Currently active sessions |
| `lightrays_sessions_launched_total` | counter | Sessions launched |
| `lightrays_sessions_stopped_total` | counter | Sessions stopped |
| `lightrays_sessions_idle_timeout_total` | counter | Sessions reaped by idle timeout |
| `lightrays_launch_stage_duration_seconds{stage}` | histogram | Duration per launch stage: `compositor`, `pulse`, `container` |
| `lightrays_launch_errors_total{stage}` | counter | Launch failures by stage |
| `lightrays_containers_started_total` | counter | Container starts |
| `lightrays_container_deaths_total{exit_code}` | counter | Container exits by code |
| `lightrays_container_last_exit_code{runtime_profile}` | gauge | Last container exit code, per profile |
| `lightrays_webrtc_connections_active` | gauge | Active WebRTC connections |
| `lightrays_webrtc_connections_total` | counter | WebRTC connections established |
| `lightrays_webrtc_failures_total` | counter | WebRTC failures |
| `lightrays_ws_reconnects_total` | counter | WebSocket reconnects within the grace window |

## API

### `POST /api/launch`

Start a streaming session. Mount, device, capability, and container-name policy
are resolved server-side from `runtime_profile`. `gow-steam` uses
the configured default game image and may receive a single validated
`docker_image` override from a trusted backend.

```json
{
  "title": "Steam",
  "width": 1920,
  "height": 1080,
  "fps": 60,
  "bitrate_kbps": 10000,
  "runtime_profile": "gow-steam",
  "docker_image": "ghcr.io/games-on-whales/steam:edge",
  "app_id": "user-guid-game-guid",
  "keyboard_layout": "de",
  "start_virtual_compositor": true,
  "start_audio_server": true,
  "render_node": "/dev/dri/renderD128"
}
```

Response:

```json
{
  "session_id": "a1b2c3d4",
  "ws_url": "/api/lightrays-ws/a1b2c3d4",
  "ws_ticket": "short-lived-jwt",
  "streaming_port": 8081,
  "ice_servers": []
}
```

### `POST /api/stop`

Stop a session and its container.

```json
{
  "session_id": "a1b2c3d4"
}
```

### `WebSocket /api/lightrays-ws/:session_id`

After launching, connect a WebSocket to the returned `ws_url` for WebRTC
signaling. Browser clients authenticate by passing `["lightrays", ws_ticket]`
as WebSocket subprotocols. Query-string bearer tokens are rejected.

**Server → Client:**

| Message | Description |
|---|---|
| `{"type": "offer", "sdp": "..."}` | WebRTC SDP offer |
| `{"type": "ice", "candidate": "...", "sdpMLineIndex": 0}` | ICE candidate |

**Client → Server:**

| Message | Description |
|---|---|
| `{"type": "answer", "sdp": "..."}` | WebRTC SDP answer |
| `{"type": "ice", "candidate": "...", "sdpMLineIndex": 0}` | ICE candidate |
| `{"type": "key", "code": "KeyA", "pressed": true}` | Keyboard input |
| `{"type": "mousemove", "dx": 5, "dy": -3}` | Relative mouse (pointer lock) |
| `{"type": "mouseabs", "x": 100, "y": 200, "w": 1920, "h": 1080}` | Absolute mouse |
| `{"type": "mousebutton", "button": 0, "pressed": true}` | Mouse button |
| `{"type": "wheel", "dx": 0, "dy": -120}` | Scroll wheel |

Input messages can also be sent over the WebRTC data channel (label: `input`) for lower latency.

### Session Flow

1. `POST /api/launch` → get `session_id` and `ws_url`
2. Open WebSocket to `ws_url`
3. Receive `offer` → create `RTCPeerConnection` → set remote description → create answer → send `answer`
4. Exchange `ice` candidates
5. Receive video/audio tracks via WebRTC
6. Send input via WebSocket or data channel
7. Use `POST /api/stop` to end the game. Closing the WebSocket detaches one client. The game and public broadcast can continue according to the configured limits.

## Architecture

```
Browser  <──WebRTC──>  lightrays (Rust)
                          ├── axum HTTP/WS server
                          ├── GStreamer WebRTC pipeline
                          ├── Smithay Wayland compositor
                          └── Docker or Kubernetes runtime
                                └── Game containers or pods
```

## Requirements

- Docker with Compose or an appropriately configured Kubernetes node
- A compatible encoder and matching GStreamer plugins
- Reachable signaling and ICE candidates, or a working TURN relay

## License

[MIT](../../LICENSE).

## Versioned game saves for Docker

Set `LIGHTRAYS_SAVE_CONFIG=/state/lightrays/saves.json` in the Lightrays service environment. For production Compose, pass the variable explicitly through a service override. Adding a name to `.env` alone does not inject it into the container. The feature is off by default. Only Docker triggers automatic backups, after confirming removal of the game container. Parking a session or connecting another device does not run the backup. Kubernetes pod deletion is asynchronous and does not trigger this hook.

Place the following operator-owned JSON in the mounted state directory. Substitute the authenticated owner subject and the complete application ID produced by Streamarr's `compute_app_id`. These can be different from the library title. A shared launcher uses one app ID, so select a save folder containing the intended games. Paths refer to the filesystem inside Lightrays.

```json
{
  "vault": "/state/lightrays/save-versions",
  "profiles": {
    "alice": {
      "alice-game": {
        "directory": "/state/lightrays/apps_state/alice/alice-game/Saves",
        "keep": 10,
        "max_bytes": 1073741824
      }
    }
  }
}
```

Only map dedicated save directories. Keep the configuration and vault outside game-writable mounts, restrict the vault to the operator, and use real directories without links. For custom homes, mount the specific save directory read-only into Lightrays. Never select a full Wine prefix. Backups skip unconfigured profiles and reject empty, oversized or linked trees. Each distinct save version is staged and published before rotating older copies. Allow space for one extra copy. The Docker hook has a 60-second timeout. Check service logs for failures.

Run the following inside Lightrays as the operator. Run manual backups only with the game stopped.

```sh
python3 -I /usr/local/lib/lightrays_saves.py backup /state/lightrays/saves.json alice alice-game
python3 -I /usr/local/lib/lightrays_saves.py list /state/lightrays/saves.json alice alice-game
python3 -I /usr/local/lib/lightrays_saves.py restore /state/lightrays/saves.json alice alice-game VERSION /state/lightrays/recovered
```

Replace VERSION with a listed ID. Restore verifies SHA-256 digests before publishing the files to a new directory. Check the recovered files and ownership before moving them to a stopped game profile. The tool leaves live saves untouched. Use an independent backup of the vault for disk failure recovery.
