---
description: Update a shared Battle.net Data directory using a private maintenance profile on a single Linux Docker host.
---

# Battle.net updates

Battle.net needs write access to its content storage (CASC) when updating
or repairing a game. Two editions can use the same `Data` directory. A
read-only mount can cause `CascLocked` or `BLZBNTAGT00001398`. End other
sessions, including parked games, before trying an update.

Use a personal installation when possible. A private profile on a writable
volume needs no extra configuration. A shared store is an opt-in option
for administrators who already manage their game files on one Docker host.

!!! warning "Test each edition"
    A launcher may write to the archives even during normal play. Verify a
    cold launch in a separate eligible account after each update. If the
    title needs writes, keep a private installation. Never grant a player's
    game write access to a shared store.

## Separate players and the updater

Use a dedicated local filesystem with Linux file locking and atomic directory
exchange. Keep unrelated applications, credentials and player homes outside
the store. Stop all previous writers and back up the matching profile and
game data before switching. Have a separate private maintenance profile and
a licensed account that can install and test every affected edition.

1. Prepare a dedicated root such as `/srv/bnet-store`, owned by root. Create
   `live`, `update` and `versions` there on the same filesystem. The three
   directories must be root-owned. Only root may write to them. Make
   `live` and `update` readable and traversable by the runner.
2. Place only a complete, verified CASC `Data` tree in `live/Data`. The
   directory must be owned by root and readable by the runner. Leave
   `update` and `versions` empty. Keep the executable, `.build.info`, product
   databases, settings, add-ons and saves in each private installation.
3. Use a matching Coordinator, runtime broker and Streamarr Wine runner.
   Give each account its own [local application binding](../../developer-guide/coordinator.md#docker-launcher-profiles)
   and private profile. Use the same group for profiles sharing a writable
   home. Use different groups for independent homes.
4. In each private installation, configure the game's `Data` link to point
   to `/opt/game/Data` **inside the container**. Preserve any existing files
   before changing paths. Confirm that game, store and account access are
   permitted for each player.

The following entries belong in the operator's read-only
`COORDINATOR_LOCAL_APPS` manifest. Replace the placeholders with actual
account and application IDs. Grant the update role to one dedicated
administrator profile only.

```json
{
  "user/<player-guid>/<game-guid>": {
    "owner": "<player-guid>",
    "image": "ghcr.io/luebke-dev/streamarr-runner-wine",
    "group": "player-one",
    "installation": "/srv/bnet-store",
    "casc": "play"
  },
  "user/<operator-guid>/<maintenance-guid>": {
    "owner": "<operator-guid>",
    "image": "ghcr.io/luebke-dev/streamarr-runner-wine",
    "group": "update-profile",
    "installation": "/srv/bnet-store",
    "casc": "update"
  }
}
```

Players read the active version. The updater sees a writable copy only after
preparation. All profiles lock the same store until Wine exits, including
during parking. Keep all access on one host. External launchers that do
not participate in this locking protocol must remain closed.

## Prepare an update

Use a trusted, root-owned checkout of the matching Streamarr version.
Run these commands from its root on the Docker host with Python 3.13 or
newer. The host tool uses the standard library. The API and game container
do not need host administrator access.

```bash
manage_battle_net_store() {
    PYTHONPATH="$PWD/apps/server/src" python3 -S -B \
        -m streamarr.modules.gaming.services.installs.casc_store \
        /srv/bnet-store "$@"
}

manage_battle_net_store plan --growth-gib 12
```

Replace 12 with the estimated extra space for the download and all blocks
the updater may rewrite. Compare `available_bytes` with `required_bytes`.
The estimate includes a 4 GiB reserve. Space can still run out if the
patch is larger than expected.

- With reflinks, run `manage_battle_net_store prepare --growth-gib 12`.
  Unchanged blocks can remain shared until a write.
- If the probe fails, plan for a full copy plus the patch. Only after
  checking free space, add `--allow-copy` to the preparation command.

!!! note "Slow launch with a private OverlayFS layer"
    A game can open its archives for writing during a normal launch.
    On ext4, [OverlayFS can copy each entire archive](https://docs.kernel.org/filesystems/overlayfs.html#non-directories)
    into the private layer even if its contents stay the same. A single
    launch can therefore copy almost the whole installation. Compare
    disk reads and writes at launch with the growth of the private layer.
    Keep that layer across sessions. Removing identical copies can make
    the next launch repeat the work. Never edit a mounted layer directly.

Launch the dedicated maintenance profile in Streamarr. Update the game,
run Battle.net's **Scan and Repair**, and test each installed edition.
Exit the game and launcher completely. Keep the current version if any
check fails.

## Publish and recover

Run `manage_battle_net_store review`. Compare the listed products with the
editions you tested. The tool checks the file layout, rejects changes to
the set of editions marked by `.residency` and fingerprints both versions.
It cannot verify store licences or tell whether the game will launch.

Copy the printed `review` value into the command below. Use `--tested` only
after a successful repair and launch of every affected edition.

```bash
review='paste-the-review-value-here'
manage_battle_net_store publish "$review" --tested
```

The host seals the candidate and switches directories atomically.
Existing sessions prevent the switch.
Keep the review value and matching private game versions for recovery.
A parked session must end before a rollback.

```bash
manage_battle_net_store rollback "$review"
```

If preparation fails, the original directory stays in place. If publication
stops after the candidate leaves staging, repeat the same publish command
only after reviewing its state. A changed fingerprint stops the operation.
If an update fails before publication, use `manage_battle_net_store set-aside`
to move the failed copy from `update/Data` to a private directory under
`versions`. The copy still takes up space. Check capacity before preparing
another update.

Rolling back CASC restores game archives only. Restore
matching private executables and installation metadata from the profile backup
if the launcher requires them.
