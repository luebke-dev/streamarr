---
description: Configure and restore game save snapshots on a Docker game host.
---

# Versioned game saves for Docker

Set `LIGHTRAYS_SAVE_CONFIG=/state/lightrays/saves.json` in the Lightrays service environment. For production Compose, pass the variable explicitly through a service override. Adding a name to `.env` alone does not inject it into the container. The feature is off by default. Only Docker triggers automatic backups, after confirming removal of the game container. Parking a session or connecting another device does not run the backup. Kubernetes pod deletion is asynchronous and does not trigger this hook.

Place the following operator-owned JSON in the mounted state directory. Substitute the authenticated owner subject and the complete application ID produced by Streamarr's `compute_app_id`. These can be different from the library title. A shared launcher uses one app ID, so select a save folder containing the intended games. Paths refer to the filesystem inside Lightrays.

```json
{
  "vault": "/state/lightrays/save-versions",
  "profiles": {
    "alice": {
      "alice-game": {
        "directory": "/state/lightrays/apps_state/alice/alice-game/Saves",
        "keep": 10,
        "max_bytes": 1073741824
      }
    }
  }
}
```

Only map dedicated save directories. Keep the configuration and vault outside game-writable mounts, restrict the vault to the operator, and use real directories without links. For custom homes, mount the specific save directory read-only into Lightrays. Never select a full Wine prefix. Backups skip unconfigured profiles and reject empty, oversized or linked trees. Each distinct save version is staged and published before rotating older copies. Allow space for one extra copy. The Docker hook has a 60-second timeout. Check service logs for failures.

Run the following inside Lightrays as the operator. Run manual backups only with the game stopped.

```sh
python3 -I /usr/local/lib/lightrays_saves.py backup /state/lightrays/saves.json alice alice-game
python3 -I /usr/local/lib/lightrays_saves.py list /state/lightrays/saves.json alice alice-game
python3 -I /usr/local/lib/lightrays_saves.py restore /state/lightrays/saves.json alice alice-game VERSION /state/lightrays/recovered
```

Replace VERSION with a listed ID. Restore verifies SHA-256 digests before publishing the files to a new directory. Check the recovered files and ownership before moving them to a stopped game profile. The tool leaves live saves untouched. Use an independent backup of the vault for disk failure recovery.
