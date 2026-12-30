---
description: Install Streamarr on Linux with Docker Compose. Configure media folders, start the setup wizard and enable optional gaming, downloads and transcoding.
search:
  boost: 1.3
---

# Server installation { #installation }

## Guided setup

On an x86-64 Linux server, open a terminal in a fresh directory. You need Bash, curl and administrator access.

```bash
curl -qfsSL --proto '=https' https://get.streamarr.luebke.dev -o streamarr.sh &&
sudo bash streamarr.sh
```

Choose your storage, GPUs and web access. Review the plan before confirming. Open the address printed in the terminal and enter your private setup key within **30 minutes**. Continue with [your first library](quick-start.md).

**Already installed?** Run `sudo bash /opt/streamarr/streamarr.sh` to open the [management menu](../administration/updates.md#manage-a-server). Use your own installation path if you changed it.

## Before you confirm

- To preview the prompts, download the file and run `bash streamarr.sh --dry-run` without sudo. You can [review the source](https://github.com/luebke-dev/streamarr/tree/main/deployment) first. The script embeds the preview's digest-pinned Compose files.
- If Docker is missing, the script can install it on supported Debian, Ubuntu and Fedora or RHEL systems with systemd. Otherwise prepare a local Docker Engine and Compose 2.24 or newer. Only the networkless [launch service](../administration/coordinator.md#docker-permissions) gets the Docker socket.
- Choose empty folders for the installation and private state. Defaults are `/opt/streamarr` for the program and `/var/lib/streamarr` for settings and data. Most settings live in PostgreSQL. [Storage advice](overview.md#storage) covers the database, cache, game installations and saves, downloads and backups.
- Pick a media root or one folder per library. Existing folders default to read-only. The server sees `/library/movies`, `/library/shows`, `/library/music`, `/library/books` and `/library/games` regardless of the host paths. Make sure UID 1001 can read the files, including on mounted shares. For imports, grant write access as well. On SELinux systems, make sure your existing media and certificate mounts are readable by the containers. The installer leaves their labels alone.
- CPU playback is the default. After you confirm, the installer [tests each selected GPU](overview.md#check-gpu-drivers) in an isolated Coordinator container. A dry run only inspects the host. Enable [game containers](#game-containers) only on a trusted host.
- On systemd hosts the script enables `streamarr.service` at boot. It leaves existing projects in place. Keep your `.env` and generated overrides with the base file.

## Access and ports

| Choice | Inbound ports | What to set up |
| --- | --- | --- |
| Local only (default) | None from the network | Open [localhost:3000/install](http://localhost:3000/install) on the host. For a remote server, run `ssh -N -L 3000:127.0.0.1:3000 user@server` on your computer, then open the same URL. |
| Existing reverse proxy | TCP 443 on your proxy | Terminate HTTPS and forward HTTP and WebSocket upgrades to `http://127.0.0.1:3000` on the host. A container's own loopback belongs to that container. |
| Caddy with Let's Encrypt | Public TCP 80 and 443 | Point public DNS at your server. Forward both ports through your router if necessary. Keep 80 reachable for [HTTP-01 validation](https://letsencrypt.org/docs/challenge-types/#http-01-challenge) and renewal. |
| Caddy with your certificate | TCP 443 from your clients | Supply readable absolute paths to a matching PEM chain and unencrypted private key. Use a certificate trusted by your devices. Renew it yourself and recreate the gateway after replacing the files. |

If you change port 3000, use your chosen port throughout. The two Caddy options use the included gateway and publish the selected ports on all interfaces. Check your firewall and [Docker's port publishing rules](https://docs.docker.com/engine/network/port-publishing/) before confirming. The script leaves router and firewall configuration to you. Keep PostgreSQL, Redis and the Coordinator API private.

Allow outbound DNS and HTTPS for image downloads and certificate requests. The optional [Streamarr Link tunnel](../administration/link.md) works without a public web port on your router.

### UDP ports for gaming

The web interface, movies, music and books need no extra inbound UDP port. Game streaming uses WebRTC. The HTTPS connection starts the session, while the player and Coordinator negotiate a separate path for the game stream.

| Connection | Where traffic must be allowed |
| --- | --- |
| Direct game on the LAN, guided setup or `gaming.yaml` | Coordinator uses the [host network](https://docs.docker.com/engine/network/drivers/host/) and picks UDP ports dynamically. Allow direct traffic between trusted game clients and the gaming host. No Docker port mapping or Internet forwarding is needed for LAN play. |
| Direct game, custom Docker bridge with `COORDINATOR_LAN_IP` | Allow **UDP 48100–48115** from trusted client networks to the gaming host and publish the same 16 ports one-to-one. [Configure the range and LAN address](../developer-guide/coordinator-streaming.md#connectivity-and-reconnects) on each gaming host. |
| STUN discovery | The default STUN destination uses outbound **UDP 19302**. If you changed the server, use its configured port. |
| [Link game relay](../administration/link.md#relay-for-games) | The player and Coordinator must be able to reach the relay. You do not need to publish a TURN listener at home. |
| [Your own TURN server](#your-own-turn-server) | Open the configured listener and relay range on the **TURN host**. For coturn the usual listener is **3478** over UDP or TCP. |

Keep the Coordinator management API (TCP 8009) and RetroArch controller ports (UDP starting at 55400) private. Clients reach them through Streamarr. If a restrictive firewall prevents direct play, [test the selected WebRTC connection](../administration/game-streaming.md#check-the-game-connection) or use a relay.

## Docker Compose

For a manual installation, download the [production file](https://raw.githubusercontent.com/luebke-dev/streamarr/main/deployment/docker/docker-compose.yml) as `compose.yaml` in an empty directory. Review the [deployment settings](#deployment-settings) before starting.

```bash
docker compose up -d --wait --wait-timeout 300
docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key
```

Open [the setup wizard](http://localhost:3000/install) and use the key from the second command. Run that command again if the key expires before you create the first administrator. The repository's top-level `compose.yaml` includes the same production file. Use `compose.dev.yaml` for source builds.

### Installing a beta or release candidate

Choose a version on [GitHub Releases](https://github.com/luebke-dev/streamarr/releases). For Beta 3 and later, download its installer in a new, empty directory. The script contains the matching Compose files and image digests.

```bash
tag=v2026.12.0-rc.1  # Use the exact published tag you selected
release="https://github.com/luebke-dev/streamarr/releases/download/$tag"
curl -qfsSL --proto '=https' "$release/streamarr.sh" -o streamarr.sh
```

After [verifying the download](#verify-a-release), run `sudo bash streamarr.sh`. For manual installation, use the same release's `compose.yaml` and follow the Compose steps above. Leave `IMAGE_TAG` unset to use the published digests. For an existing server, follow [Updates and recovery](../administration/updates.md).

Choose the same release for [Android](../user-guide/android.md) or [Desktop](../user-guide/desktop.md#installation). Removing an app can delete its offline files.

### Verify a release

With Cosign installed, use the `tag` and `release` from the preceding example. Verify the release workflow's signature first, then check the files in the download directory.

```bash
curl -qfsSL --proto '=https' "$release/SHA256SUMS" -o SHA256SUMS &&
  curl -qfsSL --proto '=https' "$release/SHA256SUMS.sigstore.json" -o SHA256SUMS.sigstore.json &&
  cosign verify-blob --bundle SHA256SUMS.sigstore.json \
    --certificate-identity "https://github.com/luebke-dev/streamarr/.github/workflows/images.yml@refs/tags/$tag" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com SHA256SUMS &&
  sha256sum --check --ignore-missing SHA256SUMS
```

Check that every file you intend to use has an **OK** line, including `streamarr.sh`. Stop if verification fails or a filename is missing.

## First run

Compose creates missing secrets and directories, starts PostgreSQL and Redis and applies database migrations. Check startup in the project directory with `docker compose ps -a`. Both `init` and `migrate` should exit with code 0. For startup failures use `docker compose logs --tail=80 init db migrate backend frontend`.

For a new key, use **First administrator key** in the [management menu](../administration/updates.md#manage-a-server). The script only shows a key in a terminal. Once the first account exists, sign in with that account. The setup wizard locks after completion.

Use the address shown in the terminal during [first-time setup](quick-start.md). Set the address your clients will use in the **Server address** step. A saved address takes precedence over `APP_URL`. Native clients require HTTPS.

## Deployment settings

Manual Compose defaults are listed below. The guided tool writes your selections into `.env` and creates `compose.override.yaml` when needed. To override a default, put the setting in `.env` next to `compose.yaml`. Keep it private. The [example](https://raw.githubusercontent.com/luebke-dev/streamarr/main/deployment/docker/.env.example) contains four settings.

| Setting | Default | When to change it |
| --- | --- | --- |
| `DATA_DIR` | `./data` | Select the storage directory before first start. Use its absolute path for game containers. Changing the directory selects a different database and keys. |
| `IMAGE_TAG` | Unset | Override the pinned Streamarr images with a version or [update channel](../administration/updates.md). |
| `FRONTEND_BIND` | `127.0.0.1` | Bind the web port to a specific LAN address for other devices. |
| `FRONTEND_PORT` | `3000` | Choose a free web port on the host. |

### Included services

Coordinator, the Link gateway and the downloaders start with the stack. The [YouTube service](../administration/downloaders.md#music-and-trailers-from-youtube) stays inactive until you register it. They communicate on the private Compose network. The default installation publishes only the web port on loopback. Remote access, download client selection and game launches stay under your control.

!!! warning "Trusted runner required"
    Compose starts `coordinator` and `coordinator-runtime` from the same image. Only `coordinator-runtime` controls the Docker daemon. Treat it as a host administrator. Keep the Coordinator API private and use reviewed images.

- **Playback**. One [Coordinator host](../administration/coordinator.md) handles file delivery, media analysis and FFmpeg. It works on the CPU by default. Give Docker access to the GPUs you want to use. Check the detected codecs and choose a GPU for each task in **Administration → Coordinator**.
- **Games**. Open **Administration → Coordinator** to set a server name, session limits, STUN and TURN. Follow [Game containers](#game-containers) before launching containerized games.
- **Downloads**. Open **Administration → Downloaders** or **Extensions** in setup to select a [built-in service](../administration/downloaders.md). Enter the NNTP credentials there. Supply your own indexers and media.
- **Link**. Pair the server when you want to use the remote services.

## Optional services

PostgreSQL handles search by default. To add Elasticsearch, set `COMPOSE_PROFILES=search` and run `docker compose up -d --wait`. Stop a service before removing its profile, for example `docker compose --profile search stop elasticsearch`. Recreate the backend and worker after enabling search so they detect Elasticsearch.

### Game containers

If you enabled gaming in the guided tool, the override is already active. The following steps cover manual installations.

The Coordinator management API starts on the internal network. To launch Docker games on a trusted Linux host, review the [gaming override](https://github.com/luebke-dev/streamarr/blob/main/deployment/docker/gaming.yaml). It enables host networking for `coordinator` and shares the session directories with `coordinator-runtime`. The latter stays offline. Keep the runner ports private, including API port 8009. Review the network for your [game runtime](../administration/game-streaming.md).

1. Set `DATA_DIR` in `.env` to the **absolute path of the existing data directory**. Check the directory before restarting.
2. Download the matching override beside the main Compose file. The Linux installer already copies it. For the preview, run `curl -fsSLo gaming.yaml https://streamarr.luebke.dev/gaming.yaml`.
3. Add `COMPOSE_FILE=compose.yaml:gaming.yaml` to `.env`. Use your actual base filename and retain existing overrides. For hardware rendering, [grant GPU access](../administration/coordinator.md#give-docker-access-to-a-gpu) and include that file too, for example `COMPOSE_FILE=compose.yaml:gaming.yaml:gpu.yaml`.
4. Run `docker compose config -q`, then `docker compose up -d --wait`. Open **Administration → Coordinator** to check the host. The built-in mount allowlist covers only the games directory under `DATA_DIR/library`. Review custom mounts separately.

For Steam and GE-Proton the installer offers an optional [AppArmor profile](../administration/game-streaming.md#apparmor-for-steam-and-ge-proton) on compatible Docker hosts. It stays off unless the host operator installs it and the Streamarr admin selects the allowed launches.

### Streamarr Link

Open [Administration → Streamarr Link](../administration/link.md) to pair your server and choose remote access, relay or encrypted backups. The Link listener stays internal. Optional Caddy sites use a separate listener. You can also pair during initial setup.

For recovery on another machine, keep the old host offline. Put the standalone Compose file and `streamarr.sh` in a clean directory. Copy the protected snapshot's `.env` or create it if absent. Use the same Link service address and a fresh absolute `DATA_DIR`. A snapshot taken **after pairing** must contain the installation identity.

Run `bash streamarr.sh fetch-link /path/to/snapshot` and enter the recovery key when prompted. The decrypted database dump appears in `recovered/`. Follow [Updates and recovery](../administration/updates.md) with the recovered file as the final argument, for example `bash streamarr.sh restore /path/to/snapshot /path/to/recovered.dump`. Keep the recovered dump private.

### Your own TURN server

Coordinator can use an existing TURN relay such as coturn on your own hardware or VPS. You can run your own relay without a Link account.

1. In **Administration → Coordinator**, select your host and open **Host settings → Network**.
2. Enable **Use my own TURN server** and enter its endpoint, for example `turn:relay.example.org:3478`. Use a dedicated TURN username and password. WebRTC clients receive these credentials. Never enter an administrator password or a TURN signing secret.
3. Save and connect from a second network. A reachable private relay takes priority. If you have enabled the Link relay it can supply short-lived credentials. For direct connections only, leave both relays off.

Keep the password field empty to retain the saved password for the same endpoint and username. Changing either requires you to enter the password again. Turning off your own relay and saving clears its credentials.

**Network** also controls STUN. Use **Sessions and disconnections** for session limits, grace periods, idle timeout and WebSocket ticket lifetime. Use **Game launch defaults** for the default game image and compositor. New connections pick up saved ICE settings and new launches use the updated image and compositor. The operator controls the set of permitted registries and host mounts.

Coordinator stores the configuration in `runner-settings.json` in its persistent state directory. Treat this file as a secret. Keep this directory in your deployment backup. Link database backups exclude it.

!!! note "Upgrading from environment settings"
    Update the API and Coordinator with the previous Compose configuration first. Review the inherited values in Coordinator and save them before switching Compose files. For Usenet, save the existing provider in Streamarr before upgrading. Keep the same data directory and remove obsolete relay and provider variables from `.env` once the saved configuration is verified.

Both Coordinator and the player must be able to reach the listener and the advertised relay address. For [coturn](https://github.com/coturn/coturn/blob/master/examples/etc/turnserver.conf), check the following settings on the **TURN server**.

- Allow the listener transports you enabled, typically UDP or TCP 3478, or TCP 5349 for TURN over TLS.
- Allow the UDP allocation range between `min-port` and `max-port`. The coturn defaults are 49152–65535. If you configured a smaller range, use that exact range. Keep it separate from direct game ports on the same host.
- [Test a relayed connection](../administration/game-streaming.md#check-the-game-connection) from a second network. A working direct connection alone does not verify TURN.

### Transcoding

Coordinator starts a separate worker for each FFmpeg, FFprobe or audio fingerprint task. Compose uses Docker. Helm uses Kubernetes Jobs. If that runtime is unavailable, the task fails. Direct play serves the original file without starting FFmpeg.

The first start may take longer while the runtime downloads the worker image and verifies the encoders. Check the [GPU configuration](../administration/coordinator.md#give-docker-access-to-a-gpu) and choose codecs and playback limits in [Administration → Coordinator → Transcoding defaults](../administration/transcoding.md#transcoding-defaults).

## Updates and recovery

Use the [update and recovery guide](../administration/updates.md) to back up your installation, change versions and [check database migrations](../administration/updates.md#database-migrations).

## Kubernetes (Helm)

[Administration → Advanced](../administration/advanced/helm.md) covers the experimental Helm deployment. It is untested on a cluster.
