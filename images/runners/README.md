# Streamarr game runners

A runner supplies the runtime. A launcher is a store recipe for the Linux or Wine runner. A game profile selects its runner or launcher and supplies the game's own launch target, settings and resource limits.

From the repository root on Linux x86-64, run the builder with Docker or select Podman for local image testing.

```sh
python3 images/runners/build.py --list
python3 images/runners/build.py all
python3 images/runners/build.py --engine podman steam epic gog amazon battlenet
```

`all` builds the common base and all seven published runners. The last example resolves five launchers to two runners. The [system table](../../docs/docs/administration/game-streaming.md#standalone-emulators) lists their prerequisites.

| Target | Contents |
| --- | --- |
| `base` | Unprivileged session user, graphics and sound libraries, startup script and the Streamarr agent |
| `linux` | Native PC games, Linux launchers and umu for opt-in GE-Proton |
| `wine` | Windows applications, store sign-in, [selectable Wine versions](../../docs/docs/administration/game-streaming.md#wine-versions), DXVK and VKD3D |
| `retro` | RetroArch, the kiosk configuration and cores built from pinned sources |
| `ps5` | KytyPS5 and corresponding source |
| `switch2` | NeXo2 and corresponding source |
| `switch` | Linux runtime for the verified Ryubing package |
| `xvalkyrie` | Wine runtime for both Xbox One and Xbox Series profiles |

The builder prepares an allowlisted context. Its agent is a Python zip application built from the same [launcher catalog, validators and inventory reader](../../apps/server/src/streamarr/integrations/launchers) as the API. The build does not require game directories, account credentials or a running server. To inspect the context, use `--context` with an empty directory.

Coordinator provides the display, controller, audio and private home. The entrypoint runs as UID 1000. A store recipe chooses an installer, trusted HTTPS hosts, a SHA-256 digest and expected executable paths. First use can involve accepting a licence and signing in. The agent reuses an existing executable, checks cached packages before use and stops on a checksum mismatch. Review the vendor package and update the recipe when the vendor replaces a download. Never put a user-provided URL or shell command in a recipe.

The inventory process scans only the current store's installation records. Its report contains identifiers and titles. Save backup and recovery run on Coordinator outside the game.

## Image contract

Each target has its own directory and Containerfile. The [base](base/Containerfile) contains the agent. CI builds it once as `ghcr.io/luebke-dev/streamarr-runner-base` and passes that build’s exact digest to every runner. Common scripts live in `shared/`. A launcher selects a runner and installs the store client at first use.

The builder writes `/opt/streamarr/runner.json` from the same platform and store catalog used by the API. It describes the image ID, supported platforms, compatible stores, home directory and per-game save folders. RetroArch also lists cores and system file requirements. The base is a build dependency and cannot run a game on its own.

The API owns the [shared software cache](../../docs/docs/administration/game-streaming.md#shared-software-cache). Coordinator accepts only package identifiers and mounts the selected version read-only. Source builds include their corresponding sources and notices. No image contains console secrets, proprietary firmware or games. Review licences, checksums and runtime tests before updating any package.

The Wine manifest advertises `wine_versions` and `default_wine`. The built-in option uses the image's Wine. For a pinned version, Coordinator passes `wine-pinned` to the same image and mounts the verified package at `/run/streamarr-packages/runtime`. The agent checks the package identity and selects the corresponding Wine tools before prefix setup. The launcher installer can use the separate `runner` mount at the same time.

## Verification

Run the offline smoke test after building. It uses disposable homes and synthetic manifests, without signing in to any store.

```sh
python3 tests/installation/test-launchers.py --engine docker base linux wine retro
```

See [game streaming](../../docs/docs/administration/game-streaming.md) and [save storage](../../docs/docs/administration/coordinator-saves.md).
