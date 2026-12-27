# Streamarr game runners

A runner supplies the runtime. A launcher is a store recipe for the Linux or Wine runner. A game profile selects its runner or launcher and supplies the game's own launch target, settings and resource limits.

From the repository root on Linux x86-64, run the builder with Docker or select Podman for local image testing.

```sh
python3 images/runners/build.py --list
python3 images/runners/build.py all
python3 images/runners/build.py --engine podman steam heroic battlenet
```

`all` builds the common base, Linux, Wine and RetroArch targets. The last example resolves three launchers to two builds. Individual standalone emulator targets are opt-in. The [system table](../../docs/docs/administration/game-streaming.md#experimental-standalone-emulators) lists their prerequisites.

| Target | Contents |
| --- | --- |
| `base` | Unprivileged session user, graphics and sound libraries, startup script and the Streamarr agent |
| `linux` | Native PC games and Linux stores |
| `wine` | Windows applications, Wine, DXVK and VKD3D |
| `retro` | RetroArch, the kiosk configuration and libretro cores |

The builder prepares an allowlisted context. Its agent is a Python zip application built from the same [launcher catalog, validators and inventory reader](../../apps/server/src/streamarr/integrations/launchers) as the API. The build does not require game directories, account credentials or a running server. To inspect the context, use `--context` with an empty directory.

Coordinator provides the display, controller, audio and private home. The entrypoint runs as UID 1000. A store recipe chooses an installer, trusted HTTPS hosts, a SHA-256 digest and expected executable paths. First use can involve accepting a licence and signing in. The agent reuses an existing executable, checks cached packages before use and stops on a checksum mismatch. Review the vendor package and update the recipe when the vendor replaces a download. Never put a user-provided URL or shell command in a recipe.

The inventory process scans only the current store's installation records. Its report contains identifiers and titles. Save backup and recovery run on Coordinator outside the game.

## Image contract

Each target has its own directory and Containerfile. The [base](base/Containerfile) contains the agent. CI builds it once as `ghcr.io/luebke-dev/streamarr-runner-base` and passes that build’s exact digest to [Linux](linux/Containerfile), [Wine](wine/Containerfile) and [RetroArch](retro/Containerfile). Common scripts live in `shared/`. A launcher selects a runner and installs the store client at first use.

The builder writes `/opt/streamarr/runner.json` from the same platform and store catalog used by the API. It describes the image ID, supported platforms, compatible stores, home directory and per-game save folders. RetroArch also lists cores and system file requirements. The base is a build dependency and cannot run a game on its own.

The standalone targets `switch`, `switch2`, `ps5`, `xboxone` and `xboxseries` can be built locally. The standard publishing workflow excludes them. Before publishing, verify a real launch on a compatible GPU, exercise save and restore, and review the exact binary licenses, source availability and third-party notices for that revision.

## Verification

Run the offline smoke test after building. It uses disposable homes and synthetic manifests, without signing in to any store.

```sh
python3 tests/installation/test-launchers.py --engine docker base linux wine retro
```

See [game streaming](../../docs/docs/administration/game-streaming.md) and [save storage](../../docs/docs/administration/coordinator-saves.md).
