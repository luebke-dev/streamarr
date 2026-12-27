---
description: Configure and restore game save snapshots on a Docker game host.
---

# Versioned game saves for Docker

## Personal backups

[Players can back up and restore saves](../user-guide/games.md#back-up-and-restore-a-game) from their own game page. For these backups, Coordinator includes a pinned [Ludusavi CLI](https://github.com/mtkennerly/ludusavi) and an offline manifest. There is no separate service or cloud account to configure. Automatic backup is off until the player enables it for a game.

- Use Docker on Linux with Landlock support. The game and backup processes coordinate through an exclusive file lock. Hosts using the same library must share the same writable Coordinator state and support shared file locks.
- Preserve `apps_state` for the live profiles and `player-saves` for the versions. Back up the latter separately for disk failure recovery. Copy the full version tree with the same user, game and profile identifiers when moving hosts. Do not mount that directory in a game container.
- Each version stores up to 4,000 files and 1 GiB. Keep space for a staging copy and a recovery snapshot. The player chooses 2–30 versions per game. Identical consecutive backups reuse the latest version.
- Coordinator checks the player's Linux home, Wine prefix or Steam and Proton installation. Only save files recognized for that game qualify. The backup excludes linked files, launcher credentials and configuration. Registry-only saves and external game directories are outside this scope. A private game-scoped RetroArch profile can also back up memory saves and states.
- Restoring requires a fresh preview and explicit confirmation. The server blocks changes during play, including parked sessions and another game using the same home. If a profile is supplied through `COORDINATOR_LOCAL_APPS`, use operator-managed directories instead.

### Where Streamarr looks

Ludusavi looks up a PC title or Steam ID first. If the title is unknown or has no matching save files, an isolated game profile can use its runner’s declared save folders. A failed discovery operation stops the backup. A shared launcher home never falls back to a directory scan.

For emulators, the ROM title may also match a different PC game. Streamarr uses the runner’s folders inside the isolated game home and gives Ludusavi an exact list of files to back up. The same player dialog can preview changes and restore a version.

| Runner | Paths inside the game home |
| --- | --- |
| RetroArch | `saves` and `states`, filtered to save RAM, clocks and state slots |
| Ryujinx | `.config/Ryujinx/bis/user/save` |
| NeXo2 | `save` |
| KytyPS5 | `_SaveData` |
| XValkyrie | The Player profile’s `saves` directory in the isolated Wine prefix |

For a custom runner, use **Libraries → Games → Runners**. Choose **Per game** and enter up to eight relative folders ending in a save directory such as `saves`, `Saved Games` or `states`. Use a dedicated folder and keep ROMs, BIOS files and credentials outside it. A changed folder selection can prevent restoration into a different location.

## Operator-managed save directories

Set `COORDINATOR_SAVE_CONFIG=/state/coordinator/saves.json` in the Coordinator service environment. For production Compose, pass the variable explicitly through a service override. Adding a name to `.env` alone does not inject it into the container. This independent operator hook is off by default. Only Docker triggers automatic backups, after confirming removal of the game container. Parking a session or connecting another device does not run the backup. Kubernetes pod deletion is asynchronous and does not trigger this hook.

Place the following operator-owned JSON in the mounted state directory. Substitute the authenticated owner subject and the complete application ID produced by Streamarr's `compute_app_id`. These can be different from the library title. A shared launcher uses one app ID, so select a save folder containing the intended games. Paths refer to the filesystem inside Coordinator.

```json
{
  "vault": "/state/coordinator/save-versions",
  "profiles": {
    "alice": {
      "alice-game": {
        "directory": "/state/coordinator/apps_state/alice/alice-game/Saves",
        "keep": 10,
        "max_bytes": 1073741824
      }
    }
  }
}
```

Only map dedicated save directories. Keep the configuration and vault outside game-writable mounts, restrict the vault to the operator, and use real directories without links. For custom homes, mount the specific save directory read-only into Coordinator. Never select a full Wine prefix. Backups skip unconfigured profiles and reject empty, oversized or linked trees. Each distinct save version is staged and published before rotating older copies. Allow space for one extra copy. The Docker hook has a 60-second timeout. Check service logs for failures.

Run the following inside Coordinator as the operator. Run manual backups only with the game stopped.

```sh
python3 -I /usr/local/lib/coordinator_saves.py backup /state/coordinator/saves.json alice alice-game
python3 -I /usr/local/lib/coordinator_saves.py list /state/coordinator/saves.json alice alice-game
python3 -I /usr/local/lib/coordinator_saves.py restore /state/coordinator/saves.json alice alice-game VERSION /state/coordinator/recovered
```

Replace VERSION with a listed ID. Restore verifies SHA-256 digests before publishing the files to a new directory. Check the recovered files and ownership before moving them to a stopped game profile. The tool leaves live saves untouched. Use an independent backup of the vault for disk failure recovery.
