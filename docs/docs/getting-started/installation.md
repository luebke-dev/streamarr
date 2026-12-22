---
description: Install Streamarr on Linux with Docker Compose. Configure media folders, start the setup wizard and enable optional gaming, downloads and transcoding.
search:
  boost: 1.3
---

# Server installation { #installation }

Choosing a machine or checking an existing NAS? See the [hardware guide](hardware.md) for CPU, memory, graphics, storage and network recommendations.

The preview Compose file pins each image by digest. Downloading that file selects a tested build. To install a published beta, use the matching release files below. On a Linux host with Docker Engine and Compose 2.24 or newer, create a dedicated directory and download the production file.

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

This example sets `IMAGE_TAG` explicitly for the older `2026.12.0-beta.2` stack. For releases that include image digests, leave it unset to preserve those pins.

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
| `IMAGE_TAG` | Unset | Override the pinned Streamarr images with a version or [update channel](../administration/updates.md). |
| `FRONTEND_BIND` | `127.0.0.1` | Bind the web port to a specific LAN address for other devices. |
| `FRONTEND_PORT` | `3000` | Choose a free web port on the host. |

### Included services

Lightrays, the Link gateway, Streamarr Usenet and Streamarr Torrent start with the stack. They communicate on the private Compose network. The default installation publishes only the web port. Remote access, download client selection and game launches stay under your control.

!!! warning "Trusted runner required"
    Compose gives Lightrays the Docker socket for isolated media workers. Access to this socket grants control of the Docker host. Keep Lightrays private and trust only reviewed images. The API, Python workers and individual media or game containers never receive the socket.

- **Playback**. One [Lightrays host](../administration/lightrays.md) handles file delivery, media analysis and FFmpeg. It works on the CPU by default. Give Docker access to the GPUs you want to use. Check the detected codecs and choose a GPU for each task in **Administration → Lightrays**.
- **Games**. Open **Administration → Lightrays** to set a server name, session limits, STUN and TURN. Follow [Game containers](#game-containers) before launching containerized games.
- **Downloads**. Open **Administration → Downloaders** or **Extensions** in setup to select a [built-in service](../administration/downloaders.md). Enter the NNTP credentials there. Supply your own indexers and media.
- **Link**. Pair the server when you want to use the remote services.

## Optional services

PostgreSQL handles search by default. To add Elasticsearch, set `COMPOSE_PROFILES=search` and run `docker compose up -d --wait`. The optional `sabnzbd` profile remains available for an external client. A comma-separated list enables both. Stop a service before removing its profile, for example `docker compose --profile search stop elasticsearch`. Recreate the backend and worker after enabling search so they detect Elasticsearch.

### Game containers

The Lightrays management API starts on the internal network. To launch Docker games on a trusted Linux host, review the [gaming override](https://github.com/luebke-dev/streamarr/blob/main/deployment/docker/gaming.yaml). It enables host networking and passes the directories needed for game sessions. Keep the runner ports private, including API port 8009. Review the network for your [game runtime](../administration/game-streaming.md).

1. Set `DATA_DIR` in `.env` to the **absolute path of the existing data directory**. Check the directory before restarting.
2. Download the matching override beside the main Compose file. The Linux installer already copies it. For the preview, run `curl -fsSLo gaming.yaml https://streamarr.luebke.dev/gaming.yaml`.
3. Add `COMPOSE_FILE=compose.yaml:gaming.yaml` to `.env`. Use `docker-compose.yml` as the first filename for the installer. For hardware rendering, [grant GPU access](../administration/lightrays.md#give-docker-access-to-a-gpu) and include that file too, for example `COMPOSE_FILE=compose.yaml:gaming.yaml:gpu.yaml`.
4. Run `docker compose config -q`, then `docker compose up -d --wait`. Refresh **Administration → Lightrays**. The built-in mount allowlist covers only the games directory under `DATA_DIR/library`. Review custom mounts separately.

### Streamarr Link

Open [Administration → Streamarr Link](../administration/link.md) to pair your server and choose remote access, relay or encrypted backups. The bundled gateway stays internal until you enable remote access. You can also pair during initial setup.

For recovery on another machine, keep the old host offline. Put the standalone Compose file and `manage.sh` in a clean directory. Copy the protected snapshot's `.env` or create it if absent. Use the same Link service address and a fresh absolute `DATA_DIR`. A snapshot taken **after pairing** must contain the installation identity.

Run `bash manage.sh fetch-link /path/to/snapshot` and enter the recovery key when prompted. The decrypted database dump appears in `recovered/`. Follow [Updates and recovery](../administration/updates.md) with the recovered file as the final argument, for example `bash manage.sh restore /path/to/snapshot /path/to/recovered.dump`. Keep the recovered dump private.

### Your own TURN server

Lightrays can use an existing TURN relay such as coturn on your own hardware or VPS. You can run your own relay without a Link account.

1. In **Administration → Lightrays**, select your host and open **Host settings → Network**.
2. Enable **Use my own TURN server** and enter its endpoint, for example `turn:relay.example.org:3478`. Use a dedicated TURN username and password. WebRTC clients receive these credentials. Never enter an administrator password or a TURN signing secret.
3. Save and connect from a second network. A reachable private relay takes priority. If you have enabled the Link relay it can supply short-lived credentials. For direct connections only, leave both relays off.

Keep the password field empty to retain the saved password for the same endpoint and username. Changing either requires you to enter the password again. Turning off your own relay and saving clears its credentials.

**Network** also controls STUN. Use **Sessions and disconnections** for session limits, grace periods, idle timeout and WebSocket ticket lifetime. Use **Game launch defaults** for the default game image and compositor. New connections pick up saved ICE settings and new launches use the updated image and compositor. The operator controls the set of permitted registries and host mounts.

Lightrays stores the configuration in `runner-settings.json` in its persistent state directory. Treat this file as a secret. Keep this directory in your deployment backup. Link database backups exclude it.

!!! note "Upgrading from environment settings"
    Update the API and Lightrays with the previous Compose configuration first. Review the inherited values in Lightrays and save them before switching Compose files. For Usenet, save the existing provider in Streamarr before upgrading. Keep the same data directory and remove obsolete relay and provider variables from `.env` once the saved configuration is verified.

Both Lightrays and the player must be able to reach the listener and the advertised relay address. Allow the configured UDP relay port range on the TURN host. When testing from a different network, check for a selected ICE candidate pair with a `relay` candidate in the browser's WebRTC diagnostics. A successful direct connection does not test TURN.

### Transcoding

Lightrays starts a separate worker for each FFmpeg, FFprobe or audio fingerprint task. Compose uses Docker. Helm uses Kubernetes Jobs. If that runtime is unavailable, the task fails. Direct play serves the original file without starting FFmpeg.

The first start may take longer while the runtime downloads the worker image and verifies the encoders. Check the [GPU configuration](../administration/lightrays.md#give-docker-access-to-a-gpu) and choose codecs and playback limits in [Administration → Lightrays → Transcoding defaults](../administration/transcoding.md#transcoding-defaults).

## Updates and recovery

Already running Streamarr? Use the [update and recovery guide](../administration/updates.md) before changing versions.

- [Preserve downloader queues](../administration/updates.md#preserve-downloader-queues-on-an-upgrade){ #preserve-downloader-queues-on-an-upgrade }
- [Review changes for existing installations](../administration/updates.md#existing-installations){ #existing-installations }
- [Check database migrations](../administration/updates.md#database-migrations){ #database-migrations }

## Kubernetes (Helm)

See the [Helm prerequisites and rendering example](../deployment/overview.md#kubernetes-helm). In particular, prepare access to the database before the first migration hook.
