# Deploying Streamarr

Follow the [installation guide](../docs/docs/getting-started/installation.md) for a single Linux host.

- [Production Compose](docker/docker-compose.yml) runs standalone. Copy it to an empty directory as `compose.yaml` and run `docker compose up -d --wait --wait-timeout 300`.
- [Optional configuration](docker/.env.example) covers storage, versions and web ports. Built-in Lightrays handles CPU and GPU transcoding. Only [Docker games](docker/gaming.yaml) and [isolated FFmpeg containers](docker/transcoding.yaml) need the Docker socket on that host.
- [manage.sh](docker/manage.sh) handles database and key snapshots, updates and restore.
- [install.sh](install.sh) optionally sets up Docker and systemd around the same production file.
- [Deployment overview](../docs/docs/deployment/overview.md) covers Kubernetes and Podman. The repository root `compose.yaml` includes the production file. Use [compose.dev.yaml](../compose.dev.yaml) for source builds.

Run `bash tests/installation/test-installer.sh` from the repository root for offline configuration checks. Set `STREAMARR_TEST_SETUP_KEY` to the output of `docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key` for that disposable project. Run `node tests/e2e/test-browser.cjs` with Playwright and Chromium only against a fresh disposable instance. It creates an administrator and enables a built-in library.

After the empty-library test on a disposable project, run `tests/installation/first-media.sh`, then `tests/installation/test-media-runners.sh "$STREAMARR_TEST_CREDENTIAL_FILE"`. This adds a second runner and exercises playback, host draining and loss of that runner. On a machine with a VA-API H.264 encoder, set `TEST_RUNNER_DRM` to a single render node for the second command to verify GPU detection, CPU selection and GPU pinning.

## Podman Quadlet

The [unit templates](quadlets/) use SABnzbd for downloads and publish the API directly on port 8000. Compose and Helm support the built-in torrent and Usenet services. Review [the deployment differences](../docs/docs/deployment/overview.md#podman-quadlets) before choosing.

### Installing the quadlets

1. Edit `Image=` to match an available registry and version. The templates include legacy registry names. See the [published image mapping](helm/streamarr/README.md#image-mapping).
2. Prepare `/etc/streamarr/streamarr.env` privately. Check the actual environment, published ports and bind mounts for each unit. Supply library paths and permissions for any additional media types you need. Review Docker socket access and the game host requirements.
3. Include `streamarr.network` so the units can resolve each other. Check the generated service definitions before starting workloads. Run these commands from `deployment/`.

```bash
sudo cp quadlets/*.container quadlets/streamarr.network /etc/containers/systemd/
sudo systemctl daemon-reload
```

The units use `WantedBy=default.target`. To start them now, include the dependencies explicitly. `After=` sets an order without starting the other service. Omit optional units that you have not configured.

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

Run migrations before the application processes start.

- Compose uses a one-shot `migrate` service. The API, worker and scheduler wait for a successful exit. Check `docker compose logs migrate` if startup stalls.
- The [Helm chart](helm/streamarr/README.md#database-and-credentials) runs a migration hook before install and upgrade. The database and referenced Secrets need to be ready when it runs.
- Quadlet uses `streamarr-migrate.service` with `Type=oneshot` and `RemainAfterExit=yes`. After changing images, stop the application services and explicitly restart the migration unit. Check its exit status before resuming the application.

## Elasticsearch version

The application uses a 9.x Elasticsearch client. With production Compose, PostgreSQL handles search by default. The optional `search` profile reads `ES_IMAGE_TAG` and defaults to `9.2.0`. Quadlet and Helm have separate image settings. Review those values and the index upgrade path before changing versions.

## Lightrays

Pass devices to Lightrays in a local Compose override. Setup and the admin
page display its detected GPUs and tested codecs. Follow the [host guide](../docs/docs/administration/lightrays.md)
to assign tasks, add a second host with [runner.yaml](docker/runner.yaml)
or enable games on it with [runner-gaming.yaml](docker/runner-gaming.yaml).
