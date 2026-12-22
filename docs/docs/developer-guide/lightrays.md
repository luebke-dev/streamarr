---
description: Run a standalone Lightrays host, configure game containers and troubleshoot launcher profiles.
---

# Lightrays development

Lightrays is the Rust service in [services/lightrays](https://github.com/luebke-dev/streamarr/tree/main/services/lightrays).
The [host guide](../administration/lightrays.md) covers media files, FFmpeg jobs and multiple hosts.
The following examples focus on the game runtime.

## Source layout

Start at `src/main.rs` for service startup and `src/server/mod.rs` for the HTTP routes.

| Directory | Responsibility |
| --- | --- |
| `src/config` | Deployment constraints and live runner settings |
| `src/server` | Authentication, requests, session state, monitoring and signaling |
| `src/runtime` | Game profiles, shared workload limits, session sockets and Docker or Kubernetes launchers |
| `src/stream` | Peer connections, game audio and broadcasting |
| `src/input` | Keyboard, pointer, gamepads and clipboard |
| `src/pipeline` | Compositor, GPU frame handling, encoders and timing |
| `src/media` | File access, device probes, media jobs and recipes |
| `wayland` | GStreamer plugin build scripts, patches and hardware checks |
| `container` | Image entrypoint and game save utilities |
| `compose` | Standalone game runner examples |

The service image builds from `services/lightrays/Containerfile`. Game images live under
`images/` at the repository root. Run `cargo test --locked` in the service directory and
`cargo test --locked --test wire_contract` in `apps/client/src-tauri/player` after
changing signaling or input.

## How a game session works

```
Client   <──WebRTC──>  lightrays (Rust)
                          ├── axum HTTP/WS server
                          ├── GStreamer WebRTC pipeline
                          ├── Smithay Wayland compositor
                          └── Docker or Kubernetes runtime
                                └── Game containers or pods
```

Streamarr authenticates the user and selects a host. That host starts the game in Docker or Kubernetes.
GStreamer captures the virtual Wayland output and a per-session PulseAudio sink. Clients use the
[signaling API](lightrays-api.md) to establish WebRTC and send input.
The runtime supports [Games on Whales](https://games-on-whales.github.io/) images.

## Requirements

- Docker with Compose or an appropriately configured Kubernetes node
- A compatible encoder and matching GStreamer plugins
- Reachable signaling and ICE candidates, or a working TURN relay

## Standalone build

For standalone service development, work from `services/lightrays/compose`. Combine the base file with **one** override. Check the mounts, host networking, capabilities, Docker socket and device access in the rendered configuration first. The development override disables authentication and grants callers administrative access. Use it only on an isolated test host.

```bash
docker compose -f compose.yaml -f dev.yaml config -q
docker compose -f compose.yaml -f dev.yaml up --build
```

For the production override, supply a persistent `LIGHTRAYS_JWT_SECRET` shared with the trusted backend and restrict `LIGHTRAYS_CORS_ORIGINS` to your client origins. Keep both out of version control.

```bash
docker compose -f compose.yaml -f prod.yaml config -q
docker compose -f compose.yaml -f prod.yaml up -d --build
```

The standalone service provides an API. Check `GET /health` and `GET /ready` on its configured API port, then use a Streamarr client to play. A source bind mount alone does not recompile the server.

## Configuration

Open **Administration → Lightrays → Network and server limits** in Streamarr to manage the default game image, compositor, WebRTC servers, session limits and timers while Lightrays is running. See [relay setup and upgrades](../getting-started/installation.md#your-own-turn-server). The admin API returns a flag indicating whether a TURN password exists. WebRTC clients receive credentials to use the relay.

Keep `LIGHTRAYS_STATE_DIR` writable and persistent. The first save creates `runner-settings.json` with mode `0600`. Treat it as a secret. Saving checks the configuration revision to prevent concurrent overwrites. Reload the form if another administrator saved first.

The table lists standalone defaults. Compose and Helm may override them. After the first save, the settings file takes precedence for fields in the admin form. See the [Helm notes](https://github.com/luebke-dev/streamarr/blob/main/deployment/helm/streamarr/README.md#optional-services) for Kubernetes session placement.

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
| `LIGHTRAYS_TURN_SERVER` | *(empty)* | Your own TURN endpoint, e.g. `relay.example.org:3478`. [Setup](../getting-started/installation.md#your-own-turn-server) |
| `LIGHTRAYS_TURN_USERNAME` | *(empty)* | TURN credentials |
| `LIGHTRAYS_TURN_PASSWORD` | *(empty)* | TURN credentials |
| `LIGHTRAYS_CORS_ORIGINS` | `*` | Comma-separated allowed CORS origins |
| `LIGHTRAYS_RUNTIME` | `docker` | Runtime backend, `docker` or `kubernetes` |
| `LIGHTRAYS_DOCKER_SOCKET` | `/var/run/docker.sock` | Docker daemon socket for the trusted coordinator |
| `LIGHTRAYS_MEDIA_ENABLED` | unset | Set to `1` with a signing key and a container runtime for media work |
| `LIGHTRAYS_GAME_CONTAINERS` | `1` | Set to `0` to disable game launches independently of media jobs |
| `LIGHTRAYS_RETRO_NETWORK` | unset | Development only. Dedicated internal bridge for RetroArch UDP when the runner uses bridged networking |
| `LIGHTRAYS_K8S_NODE_NAME` | unset | Kubernetes node used for session sockets and input devices |
| `LIGHTRAYS_K8S_POD_NAME` | pod hostname | Runner Pod used to discover shared mounts and assign a Job owner |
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
| `LIGHTRAYS_DUMP_CONTAINER_LOGS` | `false` | Dump container log tails on early exit (verbose, off by default) |
| `RUST_LOG` | `info` | Log level |

## Docker launcher profiles

`LIGHTRAYS_LOCAL_APPS` points to an optional, operator-managed read-only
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

See [versioned game saves](../administration/lightrays-saves.md) for per-user snapshots.

## Stuck keys in Games on Whales sessions using Sway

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

For capture and encoder checks, use [GPU encoding](lightrays-encoding.md). For controller and reconnect tests, see [streaming clients](lightrays-streaming.md).
