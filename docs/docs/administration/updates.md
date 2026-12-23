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
| `check-gpu` | [Test GPU drivers](../getting-started/hardware.md#check-gpu-drivers) in the installed Lightrays image. Choose which cards to test. Existing permissions stay unchanged. |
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
| `beta` | Previews followed by the final release. |
| `main` or `dev` | Tested development builds on the main branch. |
| `2026.12` | Only stable fixes for December 2026. |
| `2026.12.1` | One specific release. |

The version numbers are examples. Check [published releases](https://github.com/luebke-dev/streamarr/releases) before pinning. Back up before switching channels. An older image may need a database restore after migrations.

Run `sudo bash streamarr.sh backup` **before replacing a pinned file** so you keep the original version for rollback. Review the new file and preserve the matching overrides, then run `sudo bash streamarr.sh update`.

## Restore a snapshot

Copy the private `snapshots/` directory off the host. A snapshot holds a PostgreSQL dump, keys, server configuration, saved NNTP and runner settings and the standard local override files. Treat `keys.tar` and `.env` as secrets. Back up your certificates, custom includes, media, downloads, game state and user files separately. The backup folder selected by the installer is for backups made through the app. Link backups contain database data only.

1. Prepare a **new project directory**. Copy `compose.yaml`, `streamarr.sh`, any `.env` and matching overrides from a trusted snapshot. Use a different Compose project name and free web ports. Check any explicit `COMPOSE_FILE` filenames.
2. Select a fresh absolute `DATA_DIR`. Review all paths in `compose.override.yaml`, including separate database, cache, game state and download folders. Create the required empty bind mount directories. If you use bundled HTTPS, give UID 1001 a private writable `proxy-runtime` directory under the new `DATA_DIR` and update both socket mounts. Make the intended media available. Check `docker compose config -q`.
3. Run `sudo bash streamarr.sh restore /absolute/path/to/snapshot`. The tool checks the files and refuses existing keys or a populated database. For Link recovery append the recovered dump path.
4. Verify sign-in, library paths and playback before retiring the old installation.

For a manual database restore, stop API, worker and scheduler processes first and start them again afterwards to clear cached settings.

## Database migrations

Production Compose runs `alembic upgrade head` in the one-shot `migrate` service. If it fails, run `docker compose logs --tail=80 db migrate` before retrying. Keep the database and keys together. [Other deployments](../deployment/overview.md#migrations-secrets-elasticsearch) use their own migration steps.
