---
description: Run a standalone Coordinator host, configure game containers and troubleshoot launcher profiles.
---

# Coordinator development

Coordinator is the Rust service in [services/coordinator](https://github.com/luebke-dev/streamarr/tree/main/services/coordinator).
The [host guide](../administration/coordinator.md) covers media files, FFmpeg jobs and multiple hosts.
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

The service image builds from `services/coordinator/Containerfile`. Game images live under
`images/` at the repository root. Run `cargo test --locked` in the service directory and
`cargo test --locked --test wire_contract` in `apps/client/src-tauri/player` after
changing signaling or input.

## How a game session works

```
Client   <──WebRTC──>  coordinator (Rust)
                          ├── axum HTTP/WS server
                          ├── GStreamer WebRTC pipeline
                          ├── Smithay Wayland compositor
                          ├── Private PulseAudio server per game
                          └── Unix socket → coordinator-runtime → Docker
                              or Kubernetes client → session pods
```

Streamarr authenticates the user and selects a host. That host starts the game in Docker or Kubernetes.
GStreamer captures the virtual Wayland output and a per-session PulseAudio sink. Clients use the
[signaling API](coordinator-api.md) to establish WebRTC and send input.
The runtime supports [Games on Whales](https://games-on-whales.github.io/) images.

## Requirements

- Docker with Compose or an appropriately configured Kubernetes node
- A compatible encoder and matching GStreamer plugins
- Reachable signaling and ICE candidates, or a working TURN relay

## Standalone build

For standalone service development, work from `services/coordinator/compose`. Combine the base file with **one** override. Check the mounts, host networking, capabilities, Docker socket and device access in the rendered configuration first. The development override disables authentication and grants callers administrative access. Use it only on an isolated test host.

```bash
docker compose -f compose.yaml -f dev.yaml config -q
docker compose -f compose.yaml -f dev.yaml up --build
```

For the production override, supply a persistent `COORDINATOR_JWT_SECRET` shared with the trusted backend and restrict `COORDINATOR_CORS_ORIGINS` to your client origins. Keep both out of version control.

```bash
docker compose -f compose.yaml -f prod.yaml config -q
docker compose -f compose.yaml -f prod.yaml up -d --build
```

The standalone service provides an API. Check `GET /health` and `GET /ready` on its configured API port, then use a Streamarr client to play. A source bind mount alone does not recompile the server.

## Docker runtime

The two services share a binary and version. The default process serves HTTP and WebRTC. The `runtime` subcommand accepts typed requests over `/run/streamarr-runtime/control.sock`. The `runtime-check` subcommand checks the socket and Docker connection. See [Docker permissions](../administration/coordinator.md#docker-permissions) for mounts and capabilities. The Kubernetes backend uses its own client and service account.

- `src/runtime/control` handles the private protocol, game policy and lifecycle. The launch service resolves host directories from its own mounts. It checks container ownership and uses immutable Docker IDs for operations. It can resize a game, but callers cannot supply arbitrary Docker commands.
- `src/media/executor` builds the FFmpeg arguments again from a typed recipe. Closing the job connection cancels the worker. Media inputs are checked against the launch service's mounts.
- A game has its own PulseAudio process and socket directory. Game observers reconnect after a brief launch service restart. Stopping a game releases its audio and input devices. Save backups remain with the coordinator.
- For custom game images, allow the registry in `COORDINATOR_ALLOWED_REGISTRIES` on both services. Grant extra repositories as a comma-separated list in `COORDINATOR_ALLOWED_GAME_REPOSITORIES` on `coordinator-runtime`. Use exact paths such as `registry.example.org/studio/client` without tags. The default image repository, Games on Whales images and Streamarr game, launcher and RetroArch images are built in. Registry constraints still apply.
- For custom data, set `COORDINATOR_ALLOWED_MOUNT_PREFIXES` on both services. Mirror the approved host path on the launch service under `/library` for read-only access or `/game-mounts/<name>` for a dedicated operator grant. Write access requires a writable mirror under `/game-mounts`. Keep private homes, keys and runtime files outside the allowed paths.
- Optional virtual pads require `COORDINATOR_VIRTUAL_PAD=1` and `/dev/uinput:/dev/uinput:rw` on `coordinator`. This permits creation of virtual host input devices. Use a dedicated machine. Each guest receives only its own validated input nodes. Leave physical input devices and the host udev database unmounted.
- On a Docker gaming host, set `COORDINATOR_VIRTUAL_PAD_GID` in the Compose environment to the numeric group owning virtual input events. Check `getent group input | cut -d: -f3` on that host and verify with `stat -c %g /dev/input/eventN` for the virtual pad. The isolated `coordinator-runtime` cannot stat those nodes. It passes the group only to sessions with validated virtual pads. Recreate the runtime and start a new session to apply a change.

### Test isolation

On a disposable Linux host with Docker Compose, Python 3 and FFmpeg, run the following from the repository root with a locally built runner image. The test starts two temporary guests, checks audio isolation, reconnects signaling, verifies HLS playback and stops the guests independently. The first run may pull the FFmpeg image.

```bash
python3 tests/installation/test-runtime-isolation.py streamarr-coordinator-standalone:local
```

To test a free NVIDIA GPU, append `--render /dev/dri/renderD128` with the actual node. Add `--pad` to test virtual gamepads on a dedicated host. For a rootless CPU test, specify the user daemon's Unix socket in `DOCKER_HOST` and load the images there first. The guests use a test process, with no store login or real game files.

## Configuration

Open **Administration → Coordinator → Network and server limits** in Streamarr to manage the default game image, compositor, WebRTC servers, session limits and timers while Coordinator is running. See [relay setup and upgrades](../getting-started/installation.md#your-own-turn-server). The admin API returns a flag indicating whether a TURN password exists. WebRTC clients receive credentials to use the relay.

Keep `COORDINATOR_STATE_DIR` writable and persistent. The first save creates `runner-settings.json` with mode `0600`. Treat it as a secret. Saving checks the configuration revision to prevent concurrent overwrites. Reload the form if another administrator saved first.

The table lists standalone defaults. Compose and Helm may override them. After the first save, the settings file takes precedence for fields in the admin form. See the [Helm notes](https://github.com/luebke-dev/streamarr/blob/main/deployment/helm/streamarr/README.md#optional-services) for Kubernetes session placement.

| Variable | Default | Description |
|---|---|---|
| `COORDINATOR_HOSTNAME` | `Coordinator` | Server hostname |
| `COORDINATOR_API_BIND_ADDR` | `0.0.0.0` | Management API bind address |
| `COORDINATOR_API_PORT` | `8080` | API listen port |
| `COORDINATOR_STREAMING_BIND_ADDR` | `0.0.0.0` | WebSocket streaming bind address |
| `COORDINATOR_STREAMING_PORT` | `8081` | Dedicated WebSocket listen port |
| `COORDINATOR_METRICS_BIND_ADDR` | `127.0.0.1` | Metrics bind address (localhost-only by default) |
| `COORDINATOR_METRICS_PORT` | `9090` | Prometheus metrics listen port |
| `COORDINATOR_STUN_SERVER` | `stun://stun.l.google.com:19302` | STUN server for WebRTC ICE |
| `COORDINATOR_TURN_SERVER` | *(empty)* | Your own TURN endpoint, e.g. `relay.example.org:3478`. [Setup](../getting-started/installation.md#your-own-turn-server) |
| `COORDINATOR_TURN_USERNAME` | *(empty)* | TURN credentials |
| `COORDINATOR_TURN_PASSWORD` | *(empty)* | TURN credentials |
| `COORDINATOR_CORS_ORIGINS` | `*` | Comma-separated allowed CORS origins |
| `COORDINATOR_RUNTIME` | `docker` | Runtime backend, `docker` or `kubernetes` |
| `COORDINATOR_DOCKER_SOCKET` | `/var/run/docker.sock` | Docker daemon socket inside `coordinator-runtime` only |
| `COORDINATOR_MEDIA_ENABLED` | unset | Set to `1` with a signing key and a container runtime for media work |
| `COORDINATOR_GAME_CONTAINERS` | `1` | Set to `0` to disable game launches independently of media jobs |
| `COORDINATOR_RETRO_NETWORK` | unset | Development only. Set on the launch service to select the internal bridge for RetroArch UDP. |
| `COORDINATOR_INSTANCE` | unset | Set the same instance name on both services if several runners share one Docker daemon. |
| `COORDINATOR_SESSION_CPUS`, `COORDINATOR_SESSION_MEMORY_MB`, `COORDINATOR_SESSION_PIDS_LIMIT` | unset | Host limits for each game. In Docker mode set these on `coordinator-runtime`. |
| `COORDINATOR_K8S_NODE_NAME` | unset | Kubernetes node used for session sockets and input devices |
| `COORDINATOR_K8S_POD_NAME` | pod hostname | Runner Pod used to discover shared mounts and assign a Job owner |
| `COORDINATOR_STATE_DIR` | `/etc/coordinator` | Persistent state directory |
| `COORDINATOR_GOW_IMAGE` | `ghcr.io/luebke-dev/streamarr-runner-linux:dev` | Image used by the built-in `gow-app` runtime profile |
| `COORDINATOR_GOW_COMPOSITOR` | `gamescope` | Default compositor for new sessions (`gamescope` or `sway`) |
| `COORDINATOR_JWT_SECRET` | *(empty)* | HS256 secret for JWT verification (required unless explicitly disabled) |
| `COORDINATOR_AUTH_DISABLED` | `false` | Must be `true` to start without `COORDINATOR_JWT_SECRET` |
| `COORDINATOR_MAX_SESSIONS` | `0` | Host session cap (0 = unlimited) |
| `COORDINATOR_MAX_SESSIONS_PER_USER` | `0` | Per-user host session cap (0 = unlimited) |
| `COORDINATOR_SESSION_TIMEOUT_SECS` | `3600` | Idle-based session timeout (0 = disabled) |
| `COORDINATOR_RECONNECT_GRACE_SECS` | `3600` | Time to reconnect after the last device disconnects. Explicit parking uses the session timeout. |
| `COORDINATOR_TWITCH_GRACE_SECS` | `3600` | Maximum time a public broadcast continues without any connected player, including parked games. Set to 0 to stop immediately. Ending the game always stops Twitch. |
| `COORDINATOR_WS_TICKET_TTL_SECS` | `120` | Short-lived WebSocket ticket lifetime |
| `COORDINATOR_DUMP_CONTAINER_LOGS` | `false` | Dump container log tails on early exit (verbose, off by default) |
| `RUST_LOG` | `info` | Log level |

## Docker launcher profiles

Mount the same trusted manifest read-only in both services. It can grant direct access to private host paths. Keep it outside game-writable directories.

`COORDINATOR_LOCAL_APPS` points to an optional, operator-managed read-only
JSON object keyed by the part of the application ID after the owner prefix.
For game-scoped runtimes this is the media ID. For a user-scoped runtime it
is the profile name with characters outside `[a-zA-Z0-9._-]` removed.
Use a unique ASCII profile name so two collections cannot collide.
Each entry supplies `owner`, `image` and a profile lock `group`. Treat this
file as privileged host configuration and keep private manifests out of source control.

- Use `home` and `binds` for an externally managed profile. The image tag must
  match exactly. External homes cannot use the managed Steam sandbox or integrated game backups.
- For an existing read-only PC installation, use `installation` alone. Set it
  to an absolute, operator-controlled game folder. The Linux and Wine runners
  receive that directory at `/opt/game` and keep their regular private home
  and backup support. Use the official runner repository to follow installed
  versions or specify the exact tag to pin it. No extra mounts are accepted.
  Choose a path without symlinks, never a parent that includes other users'
  data. The game container gets access to the entire directory.

For example, one standalone game can use the installed Wine runner.

```json
{
  "<game-guid>": {
    "owner": "<user-guid>",
    "image": "ghcr.io/luebke-dev/streamarr-runner-wine",
    "group": "example-install",
    "installation": "/srv/games/example"
  }
}
```

Set the in-container executable in the game's profile, for example
`/opt/game/play.exe`. Use a separate lock group per independent installation.

The optional [Battle.net data store](../administration/advanced/battlenet.md)
adds a `casc` role to an installation binding. Only the dedicated update
profile can write to staging. Keep the operator manifest read-only.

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

See [versioned game saves](../administration/coordinator-saves.md) for per-user snapshots.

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

For capture and encoder checks, use [GPU encoding](coordinator-encoding.md). For controller and reconnect tests, see [streaming clients](coordinator-streaming.md).
