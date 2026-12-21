---
description: Install Streamarr on Linux with Docker Compose. Configure media folders, start the setup wizard and enable optional gaming, downloads and transcoding.
search:
  boost: 1.3
---

# Server installation { #installation }

The commands below track the `main` image channel. For a public beta, download the matching Compose file and set the image version as described below. On a Linux host with Docker Engine and Compose 2.24 or newer, create a dedicated directory and download the production file.

## Docker Compose

```bash
mkdir streamarr && cd streamarr
curl -fsSLo compose.yaml https://raw.githubusercontent.com/luebke-dev/streamarr/main/deployment/docker/docker-compose.yml
docker compose up -d --wait --wait-timeout 300
docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key
```

Paste the setup key from the last command into the wizard. It expires after 30 minutes and stops working when the first account is created. Run the command again to replace an expired key. Keep it private.

Open [the setup wizard](http://localhost:3000/install) on the host. For a remote server, run `ssh -L 3000:127.0.0.1:3000 user@server` on your computer first. Keep setup private until the first administrator has signed in.

You can also copy `deployment/docker/docker-compose.yml` from the repository into an empty directory as `compose.yaml`. In a checkout, the top-level `compose.yaml` includes the same production file. Use `compose.dev.yaml` explicitly for development. The optional Linux installer in `deployment/install.sh` installs Docker if needed, copies the production file, and configures systemd. It refuses to overwrite an existing installation.

### Installing a beta

Choose a version on [GitHub Releases](https://github.com/luebke-dev/streamarr/releases). For a clean installation, run these commands in a new, empty directory. Use the same version for the Compose file, server images and clients.

```bash
version=2026.12.0-beta.2
curl -fsSLo compose.yaml "https://github.com/luebke-dev/streamarr/releases/download/v$version/compose.yaml" &&
  printf 'IMAGE_TAG=%s\n' "$version" > .env &&
  docker compose up -d --wait --wait-timeout 300 &&
  docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key
```

See [Android](../user-guide/android.md) for the two APK variants and [Desktop](../user-guide/desktop.md#installation) for the Linux and Windows clients. Removing an app can delete its offline files.

The four included services below describe the current preview. Older releases, including `2026.12.0-beta.2`, still use the matching release's Compose profiles.

## First run

The init container creates missing secrets and directories under `./data`. PostgreSQL 16 and Redis 7 start, Alembic migrates the database, and the API, worker, scheduler and frontend start. Only the web port is published. Check startup with `docker compose ps -a`. Both `init` and `migrate` should exit with code 0. For startup failures use `docker compose logs --tail=80 init db migrate backend frontend`.

The default host directories are `data/library/movies`, `shows`, `music`, `books` and `games` under the same library root. The server sees them under `/library`. Give the app account (UID 1001) read access to existing media and write access where needed. Init prepares empty root-owned directories and leaves existing files alone. On SELinux systems the shared mounts use `:z`. Use a dedicated data directory.

Follow [Quick Start](quick-start.md) to create the administrator, enable a library and start the first scan. For LAN access set `FRONTEND_BIND` to the server's LAN address before starting Compose. Save the browser address in the **Server address** step of setup. A saved address takes precedence over the optional `APP_URL` override. For remote access, use [Streamarr Link](../administration/link.md) or terminate HTTPS at your own reverse proxy, forward WebSocket upgrades and point the proxy at the web port.

## Deployment settings

The current preview runs without a `.env` file. To override a default, put the setting in `.env` next to `compose.yaml`. Keep it private. The [example](https://raw.githubusercontent.com/luebke-dev/streamarr/main/deployment/docker/.env.example) contains four settings.

| Setting | Default | When to change it |
| --- | --- | --- |
| `DATA_DIR` | `./data` | Select the storage directory before first start. Use its absolute path for game containers. Changing the directory selects a different database and keys. |
| `IMAGE_TAG` | `main` | Pin the Streamarr version or choose an update channel. |
| `FRONTEND_BIND` | `127.0.0.1` | Bind the web port to a specific LAN address for other devices. |
| `FRONTEND_PORT` | `3000` | Choose a free web port on the host. |

### Included services

Lightrays, the Link gateway, Streamarr Usenet and Streamarr Torrent start with the stack. They communicate on the private Compose network. The default installation publishes only the web port. Starting the stack does not link an account, enable remote access, select a download client or give Lightrays the Docker socket.

- **Playback**. One [Lightrays host](../administration/lightrays.md) handles file delivery, media analysis and FFmpeg. It works on the CPU by default. Give Docker access to the GPUs you want to use. Check the detected codecs and choose a GPU for each task in **Administration → Lightrays**.
- **Games**. Open **Administration → Lightrays** to set a server name, session limits, STUN and TURN. Follow [Game containers](#game-containers) before launching containerized games.
- **Downloads**. Open **Administration → Downloaders** or **Extensions** in setup to select a [built-in service](../administration/downloaders.md). Enter the NNTP credentials there. Supply your own indexers and media.
- **Link**. Pair the server when you want to use the remote services.

## Optional services

PostgreSQL handles search by default. To add Elasticsearch, set `COMPOSE_PROFILES=search` and run `docker compose up -d --wait`. The optional `sabnzbd` profile remains available for an external client. A comma-separated list enables both. Stop a service before removing its profile, for example `docker compose --profile search stop elasticsearch`. Recreate the backend and worker after enabling search so they detect Elasticsearch.

### Game containers

The Lightrays management API starts on the internal network. To launch Docker games on a trusted Linux host, review the [gaming override](https://github.com/luebke-dev/streamarr/blob/main/deployment/docker/gaming.yaml). It enables host networking and gives Lightrays the Docker socket, which grants control of the host. Keep the runner ports private, including API port 8009. Review the network for your [game runtime](../administration/game-streaming.md).

1. Set `DATA_DIR` in `.env` to the **absolute path of the existing data directory**. Check the directory before restarting.
2. Download the matching override beside the main Compose file. The Linux installer already copies it. For the preview, run `curl -fsSLo gaming.yaml https://streamarr.luebke.dev/gaming.yaml`.
3. Add `COMPOSE_FILE=compose.yaml:gaming.yaml` to `.env`. Use `docker-compose.yml` as the first filename for the installer. For hardware rendering, [grant GPU access](../administration/lightrays.md#give-docker-access-to-a-gpu) and include that file too, for example `COMPOSE_FILE=compose.yaml:gaming.yaml:gpu.yaml`.
4. Run `docker compose config -q`, then `docker compose up -d --wait`. Refresh **Administration → Lightrays**. The built-in mount allowlist covers only the games directory under `DATA_DIR/library`. Review custom mounts separately.

### Streamarr Link

Open [Administration → Streamarr Link](../administration/link.md) to pair your server and choose remote access, relay or encrypted backups. The bundled gateway stays internal until you enable remote access. You can also pair during initial setup.

For recovery on another machine, keep the old host offline. Put the standalone Compose file and `manage.sh` in a clean directory. Copy the protected snapshot's `.env` or create it if absent. Use the same Link service address and a fresh absolute `DATA_DIR`. A snapshot taken **after pairing** must contain the installation identity.

Run `bash manage.sh fetch-link /path/to/snapshot` and enter the recovery key when prompted. The decrypted database dump appears in `recovered/`. Follow [Updates and recovery](#updates-and-recovery) with the recovered file as the final argument, for example `bash manage.sh restore /path/to/snapshot /path/to/recovered.dump`. Keep the recovered dump private.

### Your own TURN server

Lightrays can use an existing TURN relay such as coturn on your own hardware or VPS. You can run your own relay without a Link account.

1. Open **Administration → Lightrays → Network and server limits**.
2. Enable **Use my own TURN server** and enter its endpoint, for example `turn:relay.example.org:3478`. Use a dedicated TURN username and password. WebRTC clients receive these credentials. Never enter an administrator password or a TURN signing secret.
3. Save and connect from a second network. A reachable private relay takes priority. If you have enabled the Link relay it can supply short-lived credentials. For direct connections only, leave both relays off.

Keep the password field empty to retain the saved password for the same endpoint and username. Changing either requires you to enter the password again. Turning off your own relay and saving clears its credentials.

This panel also controls STUN, global and per-user session limits, disconnect and broadcast grace periods, the idle timeout, WebSocket ticket lifetime, the default game image and the compositor. The running service applies saved settings immediately. New connections pick up the ICE settings and new game launches use the updated image and compositor. The operator controls the set of permitted registries and host mounts.

Lightrays stores the configuration in `runner-settings.json` in its persistent state directory. Treat this file as a secret. Keep this directory in your deployment backup. Link database backups exclude it.

!!! note "Upgrading from environment settings"
    Update the API and Lightrays with the previous Compose configuration first. Review the inherited values in Lightrays and save them before switching Compose files. For Usenet, save the existing provider in Streamarr before upgrading. Keep the same data directory and remove obsolete relay and provider variables from `.env` once the saved configuration is verified.

Both Lightrays and the player must be able to reach the listener and the advertised relay address. Allow the configured UDP relay port range on the TURN host. When testing from a different network, check for a selected ICE candidate pair with a `relay` candidate in the browser's WebRTC diagnostics. A successful direct connection does not test TURN.

### Transcoding

The included Lightrays service runs FFmpeg directly. CPU and [GPU transcoding](../administration/lightrays.md#give-docker-access-to-a-gpu) work without access to the Docker socket. Choose codecs and playback limits in [Administration → Transcoding](../administration/transcoding.md).

For a separate container per conversion, review the [optional override](https://github.com/luebke-dev/streamarr/blob/main/deployment/docker/transcoding.yaml). It grants Lightrays control of the Docker host. Use it only on a trusted host. The Linux installer supplies the file. For the preview, you can also download it.

```bash
curl -fsSLo transcoding.yaml https://streamarr.luebke.dev/transcoding.yaml
```

Set `COMPOSE_FILE=compose.yaml:transcoding.yaml` in `.env`, preserving any other overrides. For the installer use `docker-compose.yml` as the base name. Run `docker compose config -q`, then `docker compose up -d --wait --wait-timeout 300`. Use the same approach on a separate runner with `runner.yaml` as the base.

## Updates and recovery

During the preview, leaving `IMAGE_TAG` unset selects the `main` build. Set one value in `.env` to select the same channel for all Streamarr containers.

| IMAGE_TAG | Updates |
| --- | --- |
| `stable` | Monthly releases and fixes once published. `latest` is an alias. |
| `beta` | Previews followed by the final release. |
| `main` or `dev` | Tested development builds. The preview defaults to `main`. |
| `2026.12` | Only stable fixes for December 2026. |
| `2026.12.1` | One specific release. |

The version numbers are examples. Check [published releases](https://github.com/luebke-dev/streamarr/releases) before pinning. Back up before switching channels. An older image may need a database restore after migrations.

```bash
curl -fsSLo manage.sh https://streamarr.luebke.dev/manage.sh
bash manage.sh backup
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
- Replace any old transcoding override. Remove Docker socket and GPU grants from Python services. Reapply [GPU grants](../administration/lightrays.md#give-docker-access-to-a-gpu) to Lightrays. Verify the devices and tasks in **Administration → Lightrays**, especially if you had selected a device explicitly.
- Save the public address in **Administration → Settings**. Verify that **Lightrays** has saved your relay settings. On hosts running coturn separately, keep the credentials that service still reads.
- Save your NNTP provider in **Administration → Downloaders**. The API and downloader need the same `/run/streamarr-nntp` directory, writable only by the API. Earlier versions may offer this form only during setup. Back up the provider file and verify detection before removing old credentials.
- Remove `gaming`, `link`, `usenet` and `torrent` from `COMPOSE_PROFILES`. If this leaves no values, remove the line. Set up [host permission](#game-containers) to retain Docker gaming. Check any custom mappings, state directories and device permissions.
- The standard Compose file passes named settings to each service. Review any custom environment variables and assign them only to the services that use them. Third-party clients using old host downloader ports will need a separate, restricted mapping.

API port 8000 is internal. Point reverse proxies at port 3000. Existing development deployments with source mounts require a separate migration. Keep only one production Compose file in the project directory.


## Kubernetes (Helm)

See the [Helm prerequisites and rendering example](../deployment/overview.md#kubernetes-helm). In particular, prepare access to the database before the first migration hook.

## Podman quadlets

The [Quadlet units](../deployment/overview.md#podman-quadlets) need their network file, an environment file and host-specific image and mount settings.

## Database migrations

Production Compose runs `alembic upgrade head` in the one-shot `migrate` service. If it fails, run `docker compose logs --tail=80 db migrate` before retrying. Keep the database and keys together. [Other deployments](../deployment/overview.md#migrations-secrets-elasticsearch) use their own migration steps.
