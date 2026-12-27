# streamarr-retro — libretro (RetroArch) kiosk container

The [RetroArch runtime](../../../docs/docs/administration/game-streaming.md#retroarch) starts one game per container. Streamarr resolves a core and a ROM and launches them directly in kiosk mode. RetroArch quits when you close the game. Like [the Wine image](../wine), it runs through gamescope on a nested Wayland display.

Compose and Helm pin the bundled RetroArch image with the other Streamarr services. For a local build, select your own image in the game profile. The builder tags local development builds with `:dev`. The original seed reference `ghcr.io/luebke-dev/streamarr-retro:latest` follows the image provided by the installation while the built-in profile is unchanged.

## Launch contract

[Coordinator](../../../services/coordinator) supplies the following values and devices.

| Var / device | Meaning |
| --- | --- |
| `WAYLAND_DISPLAY` | parent compositor socket (e.g. `wayland-1`) |
| `XDG_RUNTIME_DIR` | `/tmp/sockets` (wayland + pulse sockets) |
| `PULSE_SERVER` | `unix:/tmp/sockets/pulse/native` |
| `GAMESCOPE_WIDTH/HEIGHT/REFRESH` | session geometry |
| `/dev/dri`, `/dev/uinput` | render node + virtual input |

The container profile and the game’s `app_env` supply the per-game environment.

| Var | Required | Meaning |
| --- | --- | --- |
| `RETRO_CORE` | Set by Streamarr | core name (`snes9x`) or full `*_libretro.so` / path |
| `RETRO_ROM` | yes | absolute ROM path (the game's `app_ref`) |
| `RETRO_SYSTEM_DIR` | no | BIOS dir, default `/system` (mounted read-only) |
| `GAMESCOPE_ARGS` / `RETROARCH_ARGS` | no | extra flags (word-split) |

The backend resolves `RETRO_CORE` using the [ROM path](../../../apps/server/src/streamarr/modules/gaming/services/container_profiles.py) and [platform registry](../../../apps/server/src/streamarr/modules/gaming/services/game_platforms.py). Place files with ambiguous extensions such as `.bin` or `.chd` in a named system folder. For a manual launch, `run.sh` can infer the core from a supported extension.

## Mounts (per-game, via `app_mounts`)

| Container path | Source | Notes |
| --- | --- | --- |
| `/home/retro` | per-game app-state dir | saves + savestates + config (persistent) |
| `/rom` | host ROM directory (ro) | `RETRO_ROM` points inside it |
| `/system` | host BIOS dir (ro) | when the game has a matching BIOS folder |

Use **Libraries → Games → Runners → RetroArch → BIOS and firmware** to check and supply system files under `roms/bios/<system>/`. A matching folder mounts directly at `/system`. A missing folder can prevent the core from starting a game that requires firmware. See [BIOS files](../../../docs/docs/administration/game-streaming.md#bios-files).

## Bundled cores

The [supported systems table](../../../docs/docs/administration/game-streaming.md#supported-systems) maps game folders to the default core. The [shared core catalog](../../../apps/server/src/streamarr/integrations/runner_packages/bundled.py) pins the sources included in the image. At first use, the API downloads and verifies other supported cores and Coordinator mounts the selected core read-only. A later launch can use the cached version offline.

## Saves and BIOS

Save files and save states live under `/home/retro/saves` and `/home/retro/states`. RPCS3 and shadPS4 also write native saves under the private system directory. The [runner manifest](../../../apps/server/src/streamarr/modules/gaming/services/runner_catalog.py) describes their per-console-user save folders and which read-only firmware inputs to expose. Preserve the corresponding per-game state mount. Back up your game data and user-supplied firmware separately from the Streamarr database.

## Standalone targets

The [shared runner build](..) publishes `switch`, `switch2`, `ps5` and `xvalkyrie`. Xbox One and Xbox Series use the same image and remain separate profiles. See [standalone emulators](../../../docs/docs/administration/game-streaming.md#standalone-emulators) for prerequisites and formats.

## Build

From the repository root, run the following command.

```sh
python3 images/runners/build.py retro
```
