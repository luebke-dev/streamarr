# Deploying Streamarr

Follow the [installation guide](../docs/docs/getting-started/installation.md) for a single Linux host.

- [Production Compose](docker/docker-compose.yml) runs standalone. Copy it to an empty directory as `compose.yaml` and run `docker compose up -d --wait --wait-timeout 300`.
- [Optional configuration](docker/.env.example) covers profiles and host paths. [Transcoding](docker/transcoding.yaml) requires explicit Docker socket access.
- [manage.sh](docker/manage.sh) handles database and key snapshots, updates and restore.
- [install.sh](install.sh) optionally sets up Docker and systemd around the same production file.
- [Deployment overview](../docs/docs/deployment/overview.md) covers Kubernetes and Podman. The repository root Compose file is for development.

Run `bash tests/installation/test-installer.sh` from the repository root for offline configuration checks. Set `STREAMARR_TEST_SETUP_KEY` to the output of `docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key` for that disposable project. Run `node tests/e2e/test-browser.cjs` with Playwright and Chromium only against a fresh disposable instance. It creates an administrator and a library.

## Quadlets: SABnzbd-only variant

The Quadlet model is the leanest single-host option and ships **SABnzbd as its
only downloader**. It intentionally does **not** include the Rust
spotdl/torrent/usenet downloader services or the backend nginx proxy that the
Docker Compose (prod) and Helm models run — the backend unit publishes port
8000 directly. If you need the full downloader set or the proxy, use the Docker
Compose prod model or Helm. Bringing the quadlets to full parity is deferred;
they are kept as the minimal Podman/systemd variant, not deprecated.

### Installing the quadlets

Two things are required beyond copying the unit files, and both are silent
failures if missed:

1. **Set the images to a registry you can pull from.** The units ship pointing
   at `registry.gitlab.com/streamarr.media`; the GitHub workflow publishes to
   `ghcr.io/<owner>/`. Adjust `Image=` in the units (or retag locally) to match
   where your images actually live.
2. **Copy `streamarr.network` along with the `.container` files.** The units
   reference each other by container name, and Podman only provides that name
   resolution on a network created for it. Its built-in default network has
   the DNS server disabled. Each unit carries `Network=streamarr.network`, so
   without the `.network` file the units fail to start.

```bash
sudo cp quadlets/*.container quadlets/streamarr.network /etc/containers/systemd/
sudo systemctl daemon-reload
```

Every unit carries `WantedBy=default.target`, so they all start on the next
boot. To start them now, name the units directly. `Requires=` only propagates
from `streamarr-migrate` (and from there to PostgreSQL), while Redis and
Elasticsearch appear only in `After=` lines, which order a start but do not pull
anything in, so they have to be listed:

```bash
sudo systemctl start streamarr-postgres streamarr-redis streamarr-elasticsearch \
                   streamarr-backend streamarr-scheduler streamarr-worker \
                   streamarr-lightrays streamarr-frontend streamarr-sabnzbd
```

`streamarr-migrate` runs once and is pulled in automatically by the units that
require it. Check the generated units before starting if something fails:

```bash
/usr/libexec/podman/quadlet -dryrun
sudo systemctl status streamarr-backend
journalctl -u streamarr-backend -n 50
```

## Database migrations

Migrations run as a dedicated **one-shot step that executes exactly once**
before any application process (backend / worker / scheduler) starts. The
backend container image's default `CMD` no longer runs `alembic upgrade head`
— that keeps every app container from racing to apply DDL on startup.

How the single migration step is wired in each model:

- **Compose (root dev + `docker/` prod + `install.sh` output):** a `migrate`
  service runs `alembic upgrade head` with `restart: "no"` and
  `depends_on: db (service_healthy)`. The `backend` (`backend-python`),
  `worker`, and `scheduler` services declare
  `depends_on: migrate (condition: service_completed_successfully)`, so Compose
  starts them only after the migration exits 0.

- **Helm:** a `pre-install,pre-upgrade` hook Job (`templates/migrate-job.yaml`,
  `hook-weight: -5`, `hook-delete-policy: before-hook-creation`) runs
  `alembic upgrade head` once per release before the Deployments roll out. It
  uses the `backend.python` image. Toggle via `migrations.enabled` (default
  `true`). The per-pod alembic init container was removed.

- **Quadlets:** `streamarr-migrate.container` is a `Type=oneshot`
  (`RemainAfterExit=yes`) unit running `alembic upgrade head`. The
  `streamarr-backend`, `streamarr-worker`, and `streamarr-scheduler` units order
  themselves `After=streamarr-migrate.service` and `Requires=streamarr-migrate.service`,
  so they start only once the migration has completed successfully. If you drive
  the units manually rather than via `default.target`, run
  `systemctl start streamarr-migrate.service` (and wait for it to finish) before
  starting the app units.

## Elasticsearch version

The Python client is pinned to `elasticsearch>=9.2.0` and refuses the version
handshake against an 8.x server, so every model runs Elasticsearch **9.2.0**:

- Compose (root + prod + `install.sh` output): image tag comes from
  `ES_IMAGE_TAG` (default `9.2.0`, documented in `docker/.env.example`).
- Quadlets: pinned in `streamarr-elasticsearch.container`.
- Helm: pinned via `elasticsearch.image.tag` in `values.yaml`.

### Optional Linux host graphics check

After the first Compose start, run the following from the repository root on the
same machine that runs the containers. Replace the argument with the cache
directory inside your Compose data directory.

```sh
python3 deployment/docker/probe-graphics.py /absolute/path/to/data/cache
```

The check needs FFmpeg and access to the relevant render nodes. NVIDIA checks
also use nvidia-smi. It encodes synthetic frames and tests decoding separately
for H.264, HEVC, AV1 and VP9. The setup wizard reads the resulting
`graphics-v1.json` for 30 days. Repeat after changing GPUs, drivers or FFmpeg.
A failed check can also mean the host FFmpeg lacks the relevant codec.
The test does not validate container permissions, HDR, resolution or throughput.

The setup recommendations only set preferences when the first administrator
finishes setup. Enable the optional Docker transcoding override or gaming profile
separately. Local AI device preferences apply to Docker compute jobs labeled
`streamarr.task_type=ai`. They do not provision a model or control remote services.
