# Wine runner

The Wine target extends the [shared game runner](..). Build it from the repository root.

```sh
python3 images/runners/build.py wine
```

Coordinator provides the graphics devices, user home, display, input and audio. The shared entrypoint opens the session. The agent uses `run.sh` to initialize a private 64-bit prefix and `setup_dxvk` to install the bundled Direct3D translation libraries.

Choose a Windows launcher in **Administration → Libraries → Games → Platforms & launchers**. The store is installed in the player's persistent home on first use. Multiple games using that launcher share the sign-in for that player.

For an administrator-configured standalone game, set `GAME_EXE` to the absolute path of the executable **inside the container**. `GAME_ARGS` is split into arguments without shell evaluation. Use a game-scoped home for a separate prefix. The default prefix is `/home/retro/.wine`. Setting `STREAMARR_SKIP_DXVK=1` skips the translation libraries. `STREAMARR_SKIP_VKD3D=1` skips only VKD3D. Neither option removes existing DLLs.

Set `GAME_WORKING_DIR` to an absolute path for games with a different working directory. `STREAMARR_GAME_WORKSPACE=1` prepares a private working copy of a read-only Windows installation. For NVAPI support set `DXVK_ENABLE_NVAPI=1` with DXVK enabled. The [DXVK-NVAPI](https://github.com/jp7677/dxvk-nvapi) license is included in `/opt/streamarr/nvapi/LICENSE`.

Use [game profiles](../../../docs/docs/administration/game-streaming.md#assign-a-game) for per-title overrides. Check the game and anti-cheat compatibility with Wine before enabling it.
