# streamarr-wine

This image runs a Windows game through Wine, DXVK and gamescope on a Wayland display provided by [Coordinator](../../services/coordinator). It includes Intel Vulkan and OpenGL libraries. See [game profiles](../../docs/docs/administration/game-streaming.md#pc-games-and-launch-profiles) to configure individual launchers.

Build `ghcr.io/luebke-dev/streamarr-wine:latest` locally on the game host. The tag matches the runner's registry allowlist. The release workflow excludes this image from publication.

## Why Arch Linux

gamescope, multilib Wine (needed for 32-bit games like WoW 3.3.5) and the
Intel Vulkan/GL userspace are all in the official Arch repos at current
versions, so the whole stack assembles with one `pacman -S` on a rolling
base. Only DXVK isn't packaged — it's baked from the upstream release.

## The streamarr game-container contract

coordinator runs a headless Wayland compositor (`gst-wayland-display`)
**outside** the container and captures/encodes/streams its output over
WebRTC. This image is a Wayland **client** of that compositor.

### What coordinator provides (this image only READS these)

| Injected | Value / meaning |
| --- | --- |
| `WAYLAND_DISPLAY` | parent compositor socket name, e.g. `wayland-1` |
| `XDG_RUNTIME_DIR` | `/tmp/sockets` — holds the parent wayland + pulse sockets |
| `PULSE_SERVER` | `unix:/tmp/sockets/pulse/native` |
| `GAMESCOPE_WIDTH` / `GAMESCOPE_HEIGHT` / `GAMESCOPE_REFRESH` | session geometry |
| `/dev/dri` (Intel render node), `/dev/uinput` | passed through as devices |
| bind mount at `/home/retro` | persistent per-session state (holds the WINEPREFIX) |
| GOW-legacy env (`RUN_GAMESCOPE=1`, `GOW_REQUIRED_DEVICES`, `XKB_DEFAULT_LAYOUT`, `PUID`/`PGID`) | ignored except the `GAMESCOPE_*` geometry above |

### What this image does

1. Creates/repairs the `WINEPREFIX` idempotently (`wineboot --init`).
2. Installs DXVK into the prefix on first run (`setup_dxvk install`),
   tolerant of re-runs.
3. Runs the game nested in gamescope, which connects to the parent
   compositor via `$WAYLAND_DISPLAY` and provides XWayland for the Wine
   game:
   ```sh
   exec gamescope -W "$W" -H "$H" -r "$R" -- wine "$GAME_EXE" $GAME_ARGS
   ```
   Audio routes to `PULSE_SERVER`; input comes from `/dev/uinput`.

### Launch env (set by coordinator `app_env` / admin profile)

| Var | Req | Default | Meaning |
| --- | --- | --- | --- |
| `GAME_EXE` | yes | — | absolute path to the `.exe` to run under Wine |
| `GAME_ARGS` | no | — | extra args for the game (word-split) |
| `WINEPREFIX` | no | `/home/retro/.wine` | persisted via the mounted state dir |
| `WINEARCH` | no | `win64` | runs 32-bit apps (e.g. WoW 3.3.5) via WoW64. **`win32` is not supported** by this new-WoW64 Wine build (no `i386-unix`) and is coerced to `win64` by the entrypoint |
| `GAMESCOPE_ARGS` | no | — | extra flags appended to gamescope (word-split) |
| `STREAMARR_SKIP_DXVK` | no | `0` | `1` = keep built-in wined3d instead of DXVK |
| `STREAMARR_INIT_ONLY` | no | `0` | `1` = build prefix + install DXVK, then exit (warmup) |

The game directory itself is **not** baked into the image — coordinator
bind-mounts it read-write at launch and points `GAME_EXE` at it.

## Files

- `Containerfile` for the Arch base, multilib packages and baked DXVK.
- `run.sh` — the ENTRYPOINT (`/opt/streamarr/run.sh`); implements the contract above.
- `setup_dxvk` — dependency-free DXVK installer (`/usr/local/bin/setup_dxvk`);
  copies the baked DLLs into the prefix and registers native DLL overrides.
  Auto-detects a win32 vs win64 (WoW64) prefix.

## Build

Run the following command at the repository root.

```sh
docker build -f images/wine/Containerfile -t ghcr.io/luebke-dev/streamarr-wine:latest images/wine/
```

## Smoke check

Check the installed tools without starting a game. The Vulkan probe needs the appropriate device access for a useful result.

```sh
docker run --rm --entrypoint bash ghcr.io/luebke-dev/streamarr-wine:latest -c '
  wine --version; wine64 --version; gamescope --version;
  Xwayland -version 2>&1 | head -1; winetricks --version;
  command -v setup_dxvk; vulkaninfo --summary 2>&1 | head'
```

## Check on a game host

1. Confirm that gamescope connects to the parent compositor through `WAYLAND_DISPLAY` and presents a surface.
2. Check Vulkan and the selected render node inside the game container.
3. Check audio through `PULSE_SERVER` and input through the devices assigned to the session.
4. Launch a test title using the configured Wine prefix. Verify rendering, then close and reopen the game to test persistence. Review device access and permissions before granting access to other users.
