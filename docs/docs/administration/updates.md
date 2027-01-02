---
description: Update Streamarr with Docker Compose, check database migrations and restore a server from a backup.
---

# Updates and recovery

For a fresh server, follow [Install the server](../getting-started/installation.md). Before updating, review [what to back up](maintenance.md#backups) and make sure you can restore it.

## Manage a server

Run the same script you used to install Streamarr. It opens a menu and waits for your choice.

```bash
sudo bash /opt/streamarr/streamarr.sh
```

Use the path you chose at install time. For a manual Compose installation, [download the script](https://get.streamarr.luebke.dev) into a separate directory and run `sudo bash streamarr.sh --dir /path/to/project`. Use only trusted Compose projects. Keep using any existing project name and environment overrides. Check the effective paths before changing a server.

For direct commands, run `sudo bash streamarr.sh COMMAND` from the installation directory. These commands skip the menu's confirmations.

| Command | Effect |
| --- | --- |
| `status` | Show all Compose services, including completed setup jobs. |
| `check-gpu` | [Test GPU drivers](../getting-started/overview.md#check-gpu-drivers) in the installed Coordinator image. Choose which cards to test. Existing permissions stay unchanged. |
| `start`, `stop`, `restart` | Apply the current configuration, stop services or restart them. Stopping interrupts active sessions. |
| `backup` | Write a private snapshot under `snapshots/` in this project. |
| `update` | Back up first, then pull the configured images and start with readiness checks. A failed backup cancels the update. |
| `setup-key` | Issue a new key in a private terminal before the first account exists. |
| `fetch-link SNAPSHOT` | Recover a [Link database backup](../getting-started/installation.md#streamarr-link) with the installation identity and recovery key. |
| `restore SNAPSHOT [LINK_DUMP]` | Verify and restore a trusted local snapshot into a fresh destination, optionally using the recovered database. |

## Update with Docker Compose

With `IMAGE_TAG` unset, the current preview Compose file fixes the exact Streamarr images by digest. A pull uses those same images until you update the file. To upgrade a pinned installation, back up first, download the new Compose file alongside the existing one and review your local changes before replacing it. Keep the matching runner file if you use extra hosts.

Setting `IMAGE_TAG` in `.env` overrides these pins for every Streamarr service. Choose a channel only if you want to follow its updates on each pull. Third-party images keep their own pins.

| IMAGE_TAG | Updates |
| --- | --- |
| `stable` | Monthly releases and fixes once published. `latest` is an alias. |
| `beta` | Betas, release candidates and then the final release. |
| `main` or `dev` | Tested development builds on the main branch. |
| `2026.12` | Only stable fixes for December 2026. |
| `2026.12.1` | One specific release. |

The version numbers are examples. Check [published releases](https://github.com/luebke-dev/streamarr/releases) before pinning. Back up before switching channels. An older image may need a database restore after migrations.

Run `sudo bash streamarr.sh backup` **before replacing a pinned file** so you keep the original version for rollback. Review the new file and preserve the matching overrides, then run `sudo bash streamarr.sh update`.

### Upgrading from RC2

RC3 adds no database migrations. [Back up](maintenance.md#backups), let active games, transcodes and downloads finish, then update the server, Coordinator, downloaders and clients together. You can keep your existing configuration and library index.

If you use custom scripts, check their API calls before updating. RC3 removes five setup operations and seven library settings operations. The replacement endpoints use the normal account and admin permissions. Check the request bodies when migrating a script.

| Previous calls | Use in RC3 |
| --- | --- |
| `/api/install/wizard/configuration` | Read or update `site_name` and `locale` at `/api/settings/system`. Omit the old wizard's metadata country and language fields. |
| `/api/install/wizard/user` | Sign in, read `GET /api/auth/me` and use the returned GUID with `PUT /api/users/{guid}`. |
| `/api/install/wizard/remote-access` | Set `remote_access_enabled` with `PUT /api/settings/network`. Manage [Streamarr Link](link.md) separately. |
| `/api/settings/libraries` | List libraries with `GET /api/libraries`. Change one library with `PUT /api/libraries/{guid}`. |
| Library and naming settings under `/api/settings/{library_type}` and `/api/settings/naming/{library_type}` | Read or update `/api/libraries/{library_type}/config`. |
| `/api/settings/naming/{library_type}/preview` | Send the preview request to `POST /api/libraries/{library_type}/preview-naming`. |

The initial setup key and the `/api/install/status`, `/api/install/setup`, `/api/install/wizard` and `/api/install/wizard/complete` endpoints remain available. Existing administrators can sign in as usual.

### Upgrading from RC1

RC2 adds no server database migrations. [Back up](maintenance.md#backups) and let active games, transcodes and downloads finish. Use the same release for the server, Coordinator, downloaders and clients. If you already reindexed the shared Elasticsearch catalog on RC1, you can skip that step.

- **Desktop users** on RC1 can select the **Beta / RC** update channel. Use Flatpak to update a standalone Flatpak installation.
- **Administrators** can enable [automatic video bitrate](transcoding.md#automatic-video-bitrate) under **Administration → Coordinator → Transcoding defaults**. Set **Maximum video bitrate** to **Automatic** to replace a saved limit such as 6 Mbit/s. The maximum output resolution is a separate setting.

### Upgrading from Beta 6

RC1 adds no database migrations. Back up your installation and let active games and conversions finish. Update the server, Coordinator and web client together using the files from the same release.

- **Desktop users** need to [install a release candidate manually](../user-guide/desktop.md#installation) once. The updater in Beta 6 cannot read a release candidate tag. From RC1 onward, the **Beta / RC** channel accepts both kinds of prerelease. Update standalone Flatpak bundles with Flatpak.
- **Elasticsearch users** should run **Reindex All Media (Elasticsearch)** once under **Administration → Tasks**. RC1 creates a shared catalog for all media types. It leaves the old indices intact. PostgreSQL-only servers need no reindex.
- **Administrators** should retire any integrations that call the mass operations API. Scheduled mass edits stop running. Their stored rules and history remain in the database. Smart collections and individual metadata edits still work.

### Upgrading from Beta 5

Beta 6 adds no database migrations. Back up the current installation before replacing the Compose files. If you are coming from Beta 4 or earlier, also review the steps below for your version.

1. **Check sign-in first.** For [OpenID Connect](system-configuration.md), register the public server address followed by `/api/auth/callback` at the identity provider and in Streamarr. Keep a working local administrator account during the change. Remove any custom calls to `/api/auth/background`.
2. **Update custom service commands.** The supplied Compose and Helm files already use `streamarr.runtime.api:app` for the API, `python -m streamarr.runtime.worker` for the worker and `taskiq scheduler streamarr.runtime.tasks:scheduler` for scheduled jobs. For the standalone server, use `python -m streamarr.runtime.server`.
3. **Finish active sessions and conversions.** Update the server, Coordinator, gaming override and runners together. If a Docker game cannot read a virtual controller, [check the input group](game-streaming.md#controllers) before starting a new session.
4. **Update the clients.** Check sign-in, invitations and password recovery. A private server can leave **Public registration** off and keep **Invitations** on. Verify that your mail service can deliver account confirmation and recovery links.

### Upgrading from Beta 4

Beta 5 adds a downloader service, new game storage and 21 database migrations. Changing `IMAGE_TAG` alone leaves the old service definitions and mounts in place.

1. **Check custom game profiles.** The names `ps5`, `switch`, `switch2`, `xboxone` and `xboxseries` are reserved for emulator runners. Rename any other kind of profile using one of these names and check its game assignments before upgrading. An unresolved conflict stops the migration.
2. **Prepare a rollback.** Let games and conversions finish. Run `sudo bash streamarr.sh backup` with the old files. Keep the original Compose files, overrides, keys and database dump together. Save game profiles, user files and downloader state separately. Pause transfers and stop the corresponding downloader before copying its entire SQLite data directory, including journal files.
3. **Update the stack together.** [Verify the release files](../getting-started/installation.md#verify-a-release). Use the matching `compose.yaml` and `streamarr.sh`. Keep your project name, PostgreSQL 16, `.env`, keys and absolute `DATA_DIR`. Review any `IMAGE_TAG` override. Replace `gaming.yaml` if enabled and update additional hosts with the matching runner files. Check the [storage and mount requirements](shared-games.md#prepare-the-host) before using shared games.
4. **Run the update.** Use `sudo bash streamarr.sh update`. Check `docker compose ps -a` for successful `init` and `migrate` jobs. Update clients, then verify a saved playback position, the download queue, game profiles and [effective permissions](user-management.md). Reconnect [Home Assistant](../user-guide/home-assistant.md) if moving from its MCP-based integration.
5. **Choose optional features.** Review [launcher permissions](user-management.md), [favorite cleanup](libraries.md#cleanup) and [optimization](libraries.md#optimize-favorites) before enabling them. [YouTube](downloaders.md#music-and-trailers-from-youtube) needs registration in Administration. [Installation assistance](assistant.md#help-with-game-installation) can send images of the installer to your model service. A previous text-only configuration requires a fresh opt-in.

To return to Beta 4 after migration, stop the new services and [restore the matching snapshot](#restore-a-snapshot) with the old files and keys. Starting older images against the upgraded database can leave the server unusable.

### Upgrading the Docker runner

Lightrays is now **Streamarr Coordinator**. Schedule a single maintenance window for the server, all runner hosts and apps. Old clients cannot start games with the new API.

1. Finish active games and conversions. Back up the database, settings, signing keys and game directories. Stop the old project with `docker compose down` using its original files. Keep the volumes.
2. Replace the base Compose file, installer, `gaming.yaml` if enabled and additional runner files together. Both `coordinator` and `coordinator-runtime` use the same `streamarr-coordinator` image. Only the runtime needs the Docker socket. Check [device grants and mounts](coordinator.md#docker-permissions) on both services.
3. Update custom overrides from `LIGHTRAYS_*` to `COORDINATOR_*`. Keep each host's URL, token and data directory. In custom proxies update the route prefixes to `/api/coordinator` and `/api/coordinator-ws/`. Refresh any tokens issued specifically for runner access.
4. On first startup, Compose reuses the saved signing key and moves the default `lightrays/state` directory to `coordinator/state`. If both paths contain data, stop and check the mounts before continuing. For custom paths keep the existing host storage and use the new container paths. Standalone hosts keep `runner-state` and `runner.key`.
5. Start the new stack. Check `docker compose ps -a` for successful `init` and `migrate` jobs. The database migration preserves game profiles, GPU assignments and encrypted host credentials. Install matching client builds and test one conversion and a game before reopening access.

### Upgrading from Beta 2

1. Keep the existing Compose project name, PostgreSQL 16, storage paths, keys and credentials. Take the backup with the old configuration. Keep a separate copy of the downloader state, game saves and user files.
2. Check for duplicate file records using the read-only query below. Resolve any conflicts before updating. A single video shared by two different episodes is valid.
3. Finish active playback and imports.
4. [Verify the release files](../getting-started/installation.md#verify-a-release). Replace the Compose file and management script together. Update any additional runners. Remove the Beta 2 `IMAGE_TAG` override and the `gaming`, `link`, `usenet` and `torrent` profile names. Keep any unrelated profiles.
5. Review the Docker socket grant on the trusted Coordinator host. Move GPU access to [the two Coordinator services](coordinator.md#give-docker-access-to-a-gpu) and use the matching `gaming.yaml` for Docker games. Check any custom library, cache, download and provider mounts with `docker compose config -q`.
6. Start the new stack together. Verify `init` and `migrate` exited successfully with `docker compose ps -a`. Check sign-in, a local title, **Administration → Downloaders** and the tasks assigned to each Coordinator host. Use HTTPS for native clients and install the new desktop package once by hand.

The new unique index checks the library, item and file path together. From the existing Compose directory, run the following check while the database is running.

```bash
docker compose exec -T db sh -ec 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" "$POSTGRES_DB"' <<'SQL'
SELECT library_guid, media_item_guid, file_path, count(*)
FROM media_file
WHERE library_guid IS NOT NULL AND media_item_guid IS NOT NULL AND file_path IS NOT NULL
GROUP BY library_guid, media_item_guid, file_path
HAVING count(*) > 1;
SQL
```

An empty result passes this check. If it lists rows, keep the database backup and review the affected library records before upgrading. Keep the underlying media files in place. To roll back after a migration, restore the original snapshot to fresh storage.

## Restore a snapshot

Copy the private `snapshots/` directory off the host. A snapshot holds a PostgreSQL dump, keys, server configuration, saved NNTP and runner settings, the standard local overrides and each built-in downloader’s SQLite database. The tool copies committed queue changes, including changes in the write-ahead log. A damaged database stops the update. Each database has its own snapshot time. Pause active jobs before taking a recovery snapshot to keep files in sync with the queues. Treat `keys.tar` and `.env` as secrets. Back up your certificates, custom includes, media, downloads, game state and user files separately. The backup folder selected by the installer is for backups made through the app. Link backups contain database data only.

1. Prepare a **new project directory**. Copy `compose.yaml`, `streamarr.sh`, any `.env` and matching overrides from a trusted snapshot. Use a different Compose project name and free web ports. Check any explicit `COMPOSE_FILE` filenames.
2. Select a fresh absolute `DATA_DIR`. Review all paths in `compose.override.yaml`, including separate database, cache, game state and download folders. Create the required empty bind mount directories. If you use bundled HTTPS, give UID 1001 a private writable `proxy-runtime` directory under the new `DATA_DIR` and update both socket mounts. Make the intended media available. Check `docker compose config -q`.
3. Run `sudo bash streamarr.sh restore /absolute/path/to/snapshot`. The tool checks the files and requires a fresh destination with empty database, downloader and runner state directories. For Link recovery append the recovered dump path.
4. Verify sign-in, library paths and playback before retiring the old installation.

For a manual database restore, stop API, worker and scheduler processes first and start them again afterwards to clear cached settings.

## Database migrations

Production Compose runs `alembic upgrade head` in the one-shot `migrate` service. If it fails, run `docker compose logs --tail=80 db migrate` before retrying. Keep the database and keys together. [Other deployments](../deployment/overview.md#migrations-secrets-elasticsearch) use their own migration steps.
