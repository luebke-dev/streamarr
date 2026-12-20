---
description: Install Streamarr on Linux with Docker Compose. Configure media folders, start the setup wizard and enable optional gaming, downloads and transcoding.
---

# Installation

## Docker Compose

The commands below track development builds. For a public beta, download the matching Compose file and set the image version as described below. On a Linux host with Docker Engine and Compose 2.24 or newer, create a dedicated directory and download the production file.

```bash
mkdir streamarr && cd streamarr
curl -fsSLo compose.yaml https://raw.githubusercontent.com/luebke-dev/streamarr/main/deployment/docker/docker-compose.yml
docker compose up -d --wait --wait-timeout 300
docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key
```

Paste the setup key from the last command into the wizard. It expires after 30 minutes and stops working when the first account is created. Run the command again to replace an expired key. Keep it private.

Open [the setup wizard](http://localhost:3000/install) on the host. For a remote server, run `ssh -L 3000:127.0.0.1:3000 user@server` on your computer first. Keep setup private until the first administrator has signed in.

You can also copy `deployment/docker/docker-compose.yml` from the repository into an empty directory as `compose.yaml`. The repository root contains a separate development stack. The optional Linux installer in `deployment/install.sh` installs Docker if needed, copies the production file, and configures systemd. It refuses to overwrite an existing installation.

### Installing a beta

Choose a version on [GitHub Releases](https://github.com/luebke-dev/streamarr/releases). For a clean installation, run these commands in a new, empty directory. Use the same version for the Compose file, server images and clients.

```bash
version=2026.12.0-beta.2
curl -fsSLo compose.yaml "https://github.com/luebke-dev/streamarr/releases/download/v$version/compose.yaml" &&
  printf 'IMAGE_TAG=%s\n' "$version" > .env &&
  docker compose up -d --wait --wait-timeout 300 &&
  docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key
```

Android users can install the signed **direct** APK for a direct server connection or **firebase** for push delivery through Firebase. Both use the same application ID. Install one variant at a time. If Android rejects an upgrade from a development build, check the signing certificate before uninstalling. Removing the app deletes local downloads.

### First run

The init container creates missing secrets and directories under `./data`. PostgreSQL 16 and Redis 7 start, Alembic migrates the database, and the API, worker, scheduler and frontend start. Only the web port is published. Check startup with `docker compose ps -a`. Both `init` and `migrate` should exit with code 0. For startup failures use `docker compose logs --tail=80 init db migrate backend frontend`.

The default host directories are `data/library/movies`, `shows`, `music`, `books` and `games` under the same library root. The server sees them under `/library`. Give the app account (UID 1001) read access to existing media and write access where needed. Init prepares empty root-owned directories and leaves existing files alone. On SELinux systems the shared mounts use `:z`. Use a dedicated data directory.

Follow [Quick Start](quick-start.md) to create the administrator, enable a library and start the first scan. For LAN access set `FRONTEND_BIND` to the server's LAN address before starting Compose. Save the browser address in **Setup → Network**. A saved address takes precedence over the optional `APP_URL` override. For remote access, use Streamarr Link or terminate HTTPS at your own reverse proxy, forward WebSocket upgrades and point the proxy at the web port.

### Optional services

Create a file named `.env` next to `compose.yaml` and set its permissions to `600`. [Download the example](https://raw.githubusercontent.com/luebke-dev/streamarr/main/deployment/docker/.env.example) for additional options. A minimal example for an installation on a dedicated disk is

```dotenv
DATA_DIR=/srv/streamarr/data
COMPOSE_PROFILES=search
```

Set `DATA_DIR` before first start. Changing it later selects another database and key directory. To change profiles run `docker compose up -d --wait`. Stop a service explicitly before removing its profile, for example `docker compose --profile search stop elasticsearch`. Recreate the backend and worker after enabling search so they detect Elasticsearch.

| Profile | Services and requirements |
| --- | --- |
| `search` | Elasticsearch 9.2.0. Without it Streamarr uses PostgreSQL. |
| `link` | Local TLS gateway for opt-in Streamarr Link remote access. No published ports. |
| `gaming` | Lightrays on the host network, API port 8009. Requires an absolute `DATA_DIR`, compatible GPU configuration and Docker socket access. Restrict its ports with the host firewall and configure TURN for remote clients. |
| `spotify`, `torrent`, `usenet` | Individual downloaders. Use the setup assistant to detect the internal downloaders and enter your Usenet provider credentials. |
| `sabnzbd` | Optional external Usenet client. |

### Streamarr Link

**Setup → Streamarr Link** lets you pair a server with your account during installation. You can also choose **Continue** and connect later under **Administration → Streamarr Link**. During the pilot Link is free for everyone. Self-hosting remains free with or without a Link account.

Choose **Connect server**, sign in and compare the fingerprint before approving. Pairing alone leaves public access, game relaying and backups off. Enable only the services you want. The API defaults to `https://api.streamarr.luebke.dev`. Only operators using another control service need to override `STREAMARR_CLOUD_URL` with its HTTPS origin.

For remote access, add `link` to your existing `COMPOSE_PROFILES` to use the built-in TLS gateway at `link-gateway:443`. Set `STREAMARR_LINK_GATEWAY` only if you use a different local gateway. Recreate the services. Review network and user permissions before allowing internet access. If you restrict `ALLOWED_HOSTS`, include your assigned hostname. Caddy requests a certificate on the first visit. Use the local address for administration. Disabling access closes the tunnels.

For backups, generate a recovery key and save it outside Streamarr before uploading. The only upload is the encrypted PostgreSQL dump. It includes accounts, sensitive database values, settings, library metadata and viewing history. Media files, Compose secrets and server files stay local. Keep a separate offline copy of your deployment snapshot, including the paired installation key. Nightly uploads reuse the scheduled dump and store the recovery key locally with restricted permissions. Stopping automatic backups removes that local key. The latest three completed uploads are retained, each up to 2 GiB.

To retrieve a dump, enter its key and use **Retrieve backup**. Protect the decrypted file under `DATA_DIR/backups`. On a replacement host with a trusted paired snapshot and the original Link URL in `.env`, use `bash manage.sh fetch-link /path/to/snapshot` before starting services. Choose a dump and enter its recovery key at the prompt. The file appears in `recovered/`. Use the fresh-directory restore procedure below and pass the recovered file as the final argument, for example `bash manage.sh restore /path/to/snapshot /path/to/recovered.dump`. Keep the old server offline when reusing its identity. Without the recovery key the encrypted dump cannot be decrypted.

### Your own TURN server

The `gaming` profile can use an existing TURN relay such as coturn on your own hardware or VPS. You can run your own relay without a Link account.

1. Open **Administration → Game Runtimes → Network and server limits**.
2. Enable **Use my own TURN server** and enter its endpoint, for example `relay.example.org:3478`. Use a dedicated TURN username and password. WebRTC clients receive these credentials. Never enter an administrator password or a TURN signing secret.
3. Save and connect from a second network. A reachable private relay takes priority. If you have enabled the Link relay it can supply short-lived credentials. For direct connections only, leave both relays off.

Keep the password field empty to retain the saved password for the same endpoint and username. Changing either requires you to enter the password again. Turning off your own relay and saving clears its credentials.

This panel also controls STUN, global and per-user session limits, disconnect and broadcast grace periods, the idle timeout, WebSocket ticket lifetime, the default game image and the compositor. The running service applies saved settings immediately. New connections pick up the ICE settings and new game launches use the updated image and compositor. The operator controls the set of permitted registries and host mounts.

Lightrays stores the configuration in `runner-settings.json` in its persistent state directory. Treat this file as a secret. Keep this directory in your deployment backup. Link database backups exclude it.

!!! note "Upgrading from environment settings"
    Update the API and Lightrays with the previous Compose configuration first. Review the inherited values in Game Runtimes and save them before switching Compose files. For Usenet, save the existing provider in Streamarr before upgrading. Keep the same data directory and remove obsolete relay and provider variables from `.env` once the saved configuration is verified.

Both Lightrays and the player must be able to reach the listener and the advertised relay address. Allow the configured UDP relay port range on the TURN host. When testing from a different network, check for a selected ICE candidate pair with a `relay` candidate in the browser's WebRTC diagnostics. A successful direct connection does not test TURN.

### Transcoding

The base install supports direct playback. Streamarr can launch sibling FFmpeg containers through an optional Docker override. **Access to the Docker socket gives control over the host.** Enable it only on a trusted host. The same applies to the privileged gaming profile.

```bash
curl -fsSLo transcoding.yaml https://streamarr.luebke.dev/transcoding.yaml
stat -c %g /var/run/docker.sock
```

In `.env`, set `DATA_DIR` to the **absolute path of your existing data** and `DOCKER_GID` to the number printed above. Add `COMPOSE_FILE=compose.yaml:transcoding.yaml` (use `docker-compose.yml` for the installer). Run `docker compose up -d --wait`. Configure codecs under Administration → Transcoding. Hardware acceleration is optional. Set `ENABLE_HARDWARE_ACCEL=true` and `FFMPEG_DEVICE_GIDS` where required by the device. GPU visibility inside the API container alone does not establish that the encoder works.

### Updates and recovery

During the preview, leaving `IMAGE_TAG` unset selects the latest tested `main` build. Set one value in `.env` to select the same channel for all Streamarr containers.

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

Review the helper before running it. Update takes a fresh snapshot, pulls images and starts Compose with readiness checks. It leaves local Compose files in place. Compare release configuration changes before upgrades. Copy the protected `snapshots/` directory off the host. Snapshots include a PostgreSQL dump, keys, Compose configuration and any `.env`. Keep your own overrides, media, downloads, game state and user files backed up separately.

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

Verify the database copy before upgrading. Keep the original backup until the queue is visible again. Enable the same profiles when starting the new stack.

### Existing installations

Back up the old database, configuration, media and secrets first. Keep the same PostgreSQL major version. Preserve the existing `DATA_DIR` and `.env` with the original database password and signing keys. The first run imports these keys. Replace example placeholders and select the profiles previously used. API port 8000 is internal. Point reverse proxies at port 3000. Existing development deployments with source mounts require a separate migration. Keep only one production Compose file in the project directory.


## Kubernetes (Helm)

From a repository checkout, prepare a values file with the image repositories and tags available to your cluster. Install the local chart with Helm.

```bash
helm install streamarr ./deployment/helm/streamarr -f my-values.yaml \
  --namespace streamarr --create-namespace \
  --set secrets.postgresPassword=$(openssl rand -hex 32) \
  --set secrets.secretKey=$(openssl rand -hex 32) \
  --set secrets.lightraysJwtSecret=$(openssl rand -hex 32) \
  --set secrets.downloaderWebhookSecret=$(openssl rand -hex 32)
```

Alternatively set `secrets.existingSecret` to mount a pre-provisioned Secret. Notable options in `values.yaml`:

- **External PostgreSQL** (e.g. CloudNativePG) via `postgres.enabled: false` + `postgres.external`.
- **Persistence**: `pvc` (default, needs RWX storage) or `hostPath` — required when FFmpeg transcode Job pods must see the same files as the workers.
- **Native transcoding**: the backend auto-detects Kubernetes and spawns FFmpeg/ffprobe/trickplay Jobs; the chart ships the ServiceAccount and RBAC, with node selectors via `transcoding.*`.
- **Ingress + TLS**, GPU for Lightrays, dedicated transcode/gaming node pools.

!!! warning "Helm caveats"
    Lightrays still needs the host Docker socket even on Kubernetes — schedule it on a Docker-runtime node. The Rust usenet downloader runs off-cluster in this model.

## Podman quadlets

The leanest single-host variant: systemd-managed containers with SABnzbd as the only downloader — no nginx proxy and no Rust downloader services.

1. Copy `deployment/quadlets/*.container` to `/etc/containers/systemd/`.
2. Create `/etc/streamarr/streamarr.env` (`root:root`, mode `0600`) with the same keys as the Compose `.env` (`POSTGRES_PASSWORD`, `SECRET_KEY`, `LIGHTRAYS_JWT_SECRET`, `DOWNLOADER_WEBHOOK_SECRET`, `DATA_DIR`, `PROJECT_ROOT`). Without it the units start with empty passwords and paths.
3. `systemctl daemon-reload`, then start the units. If you start them manually, run `systemctl start streamarr-migrate.service` first.

## Database migrations

Migrations run as a dedicated **one-shot Alembic step** (`alembic upgrade head`) that executes exactly once before any app process starts — application containers do not apply migrations on boot, and no manual step is required:

- **Compose / installer**: a `migrate` service; backend, worker, and scheduler wait for it via `service_completed_successfully`.
- **Helm**: a `pre-install`/`pre-upgrade` hook Job (`migrations.enabled`, default on).
- **Quadlets**: the `streamarr-migrate.service` oneshot unit, required by the app units.
