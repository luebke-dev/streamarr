---
description: Update a Docker Compose deployment, preserve queued downloads, check database migrations and recover an earlier Streamarr installation.
---

# Updates and recovery

For a fresh server, follow [Install the server](../getting-started/installation.md). Before updating, review [what to back up](maintenance.md#backups) and make sure you can restore it.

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

```bash
curl -fsSLo manage.sh https://streamarr.luebke.dev/manage.sh
bash manage.sh backup
# For pinned deployments, replace the reviewed Compose file here.
bash manage.sh update
```

Use this helper beside the standalone production file. For a checkout with the top-level include, preserve the included files too. Review the helper before running it. Update takes a fresh snapshot, pulls images and starts Compose with readiness checks. It leaves local Compose files in place. Compare release configuration changes before upgrades. Copy the protected `snapshots/` directory off the host. Snapshots include a PostgreSQL dump, keys, Compose configuration, any `.env`, and saved NNTP and runner settings. The local `keys.tar` can contain passwords. Restrict access to the snapshot. Link cloud backups still contain only database data. Keep your own overrides, media, downloads, game state and user files backed up separately.

To restore, prepare a **new project directory** and copy a trusted snapshot's `compose.yaml`, optional `.env`, any extra override files and `manage.sh` into it. Select a fresh absolute `DATA_DIR`, a free frontend port and matching database credentials. Run `bash manage.sh restore /absolute/path/to/snapshot`. The helper checks the snapshot and refuses an existing database or keys. For a manual database restore, stop API, worker and scheduler processes first and start them again afterwards to clear cached settings. Restore the media files separately. Verify sign-in and library paths before retiring the old installation.

### Preserve downloader queues on an upgrade

Older installations may keep SQLite state inside the downloader container or an anonymous volume. Before replacing the existing Compose file or removing containers, stop each enabled downloader and copy its entire `/data` directory, including journal files. Skip this step if the same directory is already mounted. Keep downloaded media in place.

Example for Torrent with the default data directory, run from the old Compose project as a user who can preserve file ownership. For Usenet change `kind` to `usenet`. Adjust `root` for a custom data directory. The example refuses to overwrite an existing destination.

```bash
(
  set -eu
  kind=torrent
  root=./data
  service="$kind-downloader"
  id=$(docker compose --profile "$kind" ps -aq "$service")
  test -n "$id"
  dest="$root/$kind/data"
  test ! -e "$dest"
  docker compose --profile "$kind" stop "$service"
  mkdir -p "$dest"
  docker cp -a "$id:/data/." "$dest/"
  ls -la "$dest"
)
```

Verify the database copy before upgrading. Keep the original backup until the queue is visible again. The current stack starts both built-in downloaders automatically.

### Existing installations

Back up the old database, configuration, media and secrets first. Keep the same PostgreSQL major version. Preserve the existing `DATA_DIR` and `.env` with the original database password and signing keys. The first run imports these keys. Replace example placeholders before starting.

Before moving to the new preview, check the following items.

- Let active games and conversions finish. Back up the shared data first. Update Lightrays, API, worker and web proxy together. The proxy authorizes requests through the API and reads media from Lightrays. Keep library and download mounts read-only on the runner. Grant write access to shared `cache` and `temp` directories.
- Remove the old `transcoding.yaml` entry from the Compose file list. Update all hosts with the matching base file. Compose now grants Lightrays the Docker socket by default. Review this host-level permission before updating. Remove Docker socket and GPU grants from Python services. Reapply [GPU grants](lightrays.md#give-docker-access-to-a-gpu) to Lightrays. Verify the devices and tasks in **Administration → Lightrays**, especially if you had selected a device explicitly.
- Save the public address in **Administration → Settings**. Verify that **Lightrays** has saved your relay settings. On hosts running coturn separately, keep the credentials that service still reads.
- Save your NNTP provider in **Administration → Downloaders**. The API and downloader need the same `/run/streamarr-nntp` directory, writable only by the API. Earlier versions may offer this form only during setup. Back up the provider file and verify detection before removing old credentials.
- Remove `gaming`, `link`, `usenet` and `torrent` from `COMPOSE_PROFILES`. If this leaves no values, remove the line. Set up [host permission](../getting-started/installation.md#game-containers) to retain Docker gaming. Check any custom mappings, state directories and device permissions.
- The standard Compose file passes named settings to each service. Review any custom environment variables and assign them only to the services that use them. Third-party clients using old host downloader ports will need a separate, restricted mapping.

API port 8000 is internal. Point reverse proxies at port 3000. Existing development deployments with source mounts require a separate migration. Keep only one production Compose file in the project directory.

## Database migrations

Production Compose runs `alembic upgrade head` in the one-shot `migrate` service. If it fails, run `docker compose logs --tail=80 db migrate` before retrying. Keep the database and keys together. [Other deployments](../deployment/overview.md#migrations-secrets-elasticsearch) use their own migration steps.
