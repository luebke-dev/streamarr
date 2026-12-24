# Deploying Streamarr

Follow the [installation guide](../docs/docs/getting-started/installation.md) for a single Linux host.

- [Production Compose](docker/docker-compose.yml) runs standalone. Copy it to an empty directory as `compose.yaml` and run `docker compose up -d --wait --wait-timeout 300`.
- [Optional configuration](docker/.env.example) covers storage, versions and web ports. Compose mounts the Docker socket only into [`coordinator-runtime`](../docs/docs/administration/coordinator.md#docker-permissions). Treat this service as a host administrator. Each media job runs in its own unprivileged container. [Games](docker/gaming.yaml) require an additional override.
- [streamarr.sh](streamarr.sh) handles both guided installation and [management](../docs/docs/administration/updates.md). Run `bash deployment/streamarr.sh --dry-run` from the repository root for a preview. Build the downloadable file with `bash deployment/streamarr.sh --bundle > streamarr.sh`. The bundle includes the same Compose files and the [Bash modules](installer/).
- [Deployment overview](../docs/docs/deployment/overview.md) covers Compose and Kubernetes. The repository root `compose.yaml` includes the production file. Use [compose.dev.yaml](../compose.dev.yaml) for source builds.

Run `bash tests/installation/test-installer.sh` from the repository root for offline configuration checks. Set `STREAMARR_TEST_HTTPS=1` to validate both Caddy configurations and exercise loopback HTTPS in isolated containers. Set `STREAMARR_TEST_SETUP_KEY` to the output of `docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key` for that disposable project. Run `node tests/e2e/test-browser.cjs` with Playwright and Chromium only against a fresh disposable instance. It creates an administrator and enables a built-in library.

After the empty-library test on a disposable project, run `tests/installation/first-media.sh`, then `tests/installation/test-media-runners.sh "$STREAMARR_TEST_CREDENTIAL_FILE"`. This adds a second runner and exercises playback, host draining and loss of that runner. On a machine with a VA-API H.264 encoder, set `TEST_RUNNER_DRM` to a single render node for the second command to verify GPU detection, CPU selection and GPU pinning.

## Database migrations

Run migrations before the application processes start.

- Compose uses a one-shot `migrate` service. The API, worker and scheduler wait for a successful exit. Check `docker compose logs migrate` if startup stalls.
- The [experimental Helm deployment](../docs/docs/administration/advanced/helm.md) is untested on a cluster. It runs a migration hook before install and upgrade. The database and referenced Secrets need to be ready when it runs.

## Elasticsearch version

The application uses a 9.x Elasticsearch client. With production Compose, PostgreSQL handles search by default. The optional `search` profile reads `ES_IMAGE_TAG` and defaults to `9.2.0`. Helm has separate image settings. Review those values and the index upgrade path before changing versions.

## Coordinator

Pass devices to Coordinator in a local Compose override. Setup and the admin
page display its detected GPUs and tested codecs. Follow the [host guide](../docs/docs/administration/coordinator.md)
to assign tasks, add a second host with [runner.yaml](docker/runner.yaml)
or enable games on it with [runner-gaming.yaml](docker/runner-gaming.yaml).
