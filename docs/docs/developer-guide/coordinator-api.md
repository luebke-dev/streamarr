---
description: Launch a session, negotiate WebRTC, stop a game and inspect Coordinator metrics.
---

# Coordinator API and metrics

These endpoints belong to the private Coordinator management service. A Streamarr client requests a session from Streamarr, which checks the current user's permissions before it contacts this service. See [Coordinator development](coordinator.md) for an isolated test environment.

## Authentication

When `COORDINATOR_JWT_SECRET` is set, management calls and session signaling require a valid HS256 token. Health and readiness probes have separate handlers. Keep the management and metrics listeners private.

- **HTTP endpoints** (`/api/launch`, `/api/stop`, `/api/stats/:session_id`):
  `Authorization: Bearer <jwt>` is required. The token's `sub` claim binds
  the resulting session to the principal. `/api/stop` and
  `/api/stats/:session_id` are restricted to the owning subject or callers
  holding the `coordinator:admin` scope.
- **WebSocket** (`/api/coordinator-ws/:session_id`): browsers connect with
  `["coordinator", ws_ticket]` as the `Sec-WebSocket-Protocol` value. The
  ticket comes from the launch response, is scoped to `coordinator:ws`,
  bound to the `session_id`, and lives for the configured WebSocket ticket
  lifetime. Query-string `?token=` is rejected.
- **Disabling auth**: set `COORDINATOR_AUTH_DISABLED=true` to start without
  a secret. All callers are then treated as anonymous admins. This is
  intended for local development and clearly logged at startup.

## Session flow

1. `POST /api/launch` → get `session_id` and `ws_url`
2. Open WebSocket to `ws_url`
3. Receive `offer` → create `RTCPeerConnection` → set remote description → create answer → send `answer`
4. Exchange `ice` candidates
5. Receive video/audio tracks via WebRTC
6. Send input via WebSocket or data channel
7. Use `POST /api/stop` to end the game. Closing the WebSocket detaches one client. The game and public broadcast can continue according to the configured limits.

## API

### `POST /api/launch`

Start a streaming session. Mount, device, capability, and container-name policy
are resolved server-side from `runtime_profile`. `gow-app` uses
the configured default game image and may receive a single validated
`docker_image` override from a trusted backend.

```json
{
  "title": "Steam",
  "width": 1920,
  "height": 1080,
  "fps": 60,
  "bitrate_kbps": 10000,
  "runtime_profile": "gow-app",
  "docker_image": "ghcr.io/luebke-dev/streamarr-runner-linux:dev",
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
  "ws_url": "/api/coordinator-ws/a1b2c3d4",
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

### `WebSocket /api/coordinator-ws/:session_id`

After launching, connect a WebSocket to the returned `ws_url` for WebRTC
signaling. Browser clients authenticate by passing `["coordinator", ws_ticket]`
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

## Observability

Prometheus metrics are exposed on `COORDINATOR_METRICS_BIND_ADDR:COORDINATOR_METRICS_PORT`
(localhost-only by default).

| Metric | Type | Notes |
|---|---|---|
| `coordinator_sessions_active` | gauge | Currently active sessions |
| `coordinator_sessions_launched_total` | counter | Sessions launched |
| `coordinator_sessions_stopped_total` | counter | Sessions stopped |
| `coordinator_sessions_idle_timeout_total` | counter | Sessions reaped by idle timeout |
| `coordinator_launch_stage_duration_seconds{stage}` | histogram | Duration per launch stage: `compositor`, `pulse`, `container` |
| `coordinator_launch_errors_total{stage}` | counter | Launch failures by stage |
| `coordinator_containers_started_total` | counter | Container starts |
| `coordinator_container_deaths_total{exit_code}` | counter | Container exits by code |
| `coordinator_container_last_exit_code{runtime_profile}` | gauge | Last container exit code, per profile |
| `coordinator_webrtc_connections_active` | gauge | Active WebRTC connections |
| `coordinator_webrtc_connections_total` | counter | WebRTC connections established |
| `coordinator_webrtc_failures_total` | counter | WebRTC failures |
| `coordinator_ws_reconnects_total` | counter | WebSocket reconnects within the grace window |
