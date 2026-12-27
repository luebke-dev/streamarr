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

The [supported systems table](../../../docs/docs/administration/game-streaming.md#supported-systems) maps game folders to the default core. The `CORES` argument in the [Containerfile](Containerfile) controls the libraries fetched at build time. Keep that list and the backend registry in sync. The image includes `mednafen_psx_hw` as an alternative to the default `pcsx_rearmed`.

## Saves and BIOS

Save files and save states live under `/home/retro/saves` and `/home/retro/states`. Preserve the corresponding per-game state mount. Back up your game data and user-supplied firmware separately from the Streamarr database.

## Local standalone targets

The [shared runner build](..) provides separate targets for `switch`, `switch2`, `ps5`, `xboxone` and `xboxseries`. See [experimental standalone emulators](../../../docs/docs/administration/game-streaming.md#experimental-standalone-emulators) for prerequisites and formats. These are local builds. Enable the corresponding built-in runner in the Games library after installing the image. The default build omits these targets and their dependencies.

```sh
python3 images/runners/build.py switch2
```

## Build

From the repository root, run the following command.

```sh
python3 images/runners/build.py retro
```
