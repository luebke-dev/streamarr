---
description: Compare Streamarr deployment options and plan storage and services for your self-hosted installation.
---

# Choose a Streamarr deployment option

For a single Linux host, follow the [Docker Compose installation guide](../getting-started/installation.md). The downloadable Compose file and the optional Linux installer use the same production definition from `deployment/docker/docker-compose.yml`. The repository root Compose file is for development.

Use the Helm chart for Kubernetes or the quadlet units for a Podman deployment managed by systemd.

### Upgrading an existing Compose installation

Remove `monitoring` from `COMPOSE_PROFILES` if you enabled it previously. The updated files no longer manage coturn, Prometheus or Grafana. Existing containers and volumes may remain. Before removing any orphaned containers, verify that remote clients can use an external TURN relay and that any monitoring data you want to keep is backed up.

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

Production options in `values.yaml`:

- **External PostgreSQL** — set `postgres.enabled: false` and point `postgres.external` at a CloudNativePG cluster (`existingSecret` supported).
- **Persistence** — `persistence.mode: pvc` (default; needs RWX-capable storage such as NFS, CephFS, or Longhorn-RWX) or `hostPath`, mounting `<hostPath.base>/data/{key}` off the node filesystem.
- **Ingress/TLS** — optional single-host Ingress with separate paths for frontend, backend, and Lightrays.
- **GPU & node pools** — `lightrays.gpu.enabled`, plus `nodeSelector`s to pin app, gaming, and transcode workloads to dedicated pools.

The backend auto-detects Kubernetes and runs FFmpeg, ffprobe, chromaprint, and trickplay work as **per-task Job pods**. The chart provisions the required ServiceAccount and Role (jobs, pods, pods/log) and forwards `transcoding.nodeSelector`/`tolerations` to every spawned Job.

!!! warning "Known caveats"
    - **Lightrays has no Kubernetes session provider yet** — it mounts the host Docker socket, so schedule it on a node running Docker as the container runtime, not pure containerd.
    - **`hostPath` persistence is required** when transcode Job pods must see the same files as the app pods; pin both to the same node pool.
    - **The Rust usenet downloader runs off-cluster** in the Helm model and is reached via `downloaders.usenetRemote.url` or an rclone-mounted download share.

## Podman quadlets

The leanest single-host option: systemd `.container` units with SABnzbd as the **only** downloader — no Rust downloader services and no nginx backend proxy (the backend unit publishes port 8000 directly). Secrets come from `EnvironmentFile=/etc/streamarr/streamarr.env` (`root:root`, mode `0600`); without it the units start with empty passwords and paths.

### The shared network

The units address each other by container name (`streamarr-postgres`, `streamarr-redis`, `streamarr-elasticsearch`, `streamarr-lightrays`). That lookup only works on a network with the built-in DNS server enabled, and Podman's default network ships with DNS **off**. Left on the default network, every unit resolves nothing and the stack fails at startup on the first database connection.

The `streamarr.network` unit in `deployment/quadlets/` defines such a network, and each container unit joins it with `Network=streamarr.network`. Install the `.network` file alongside the `.container` files, otherwise the units cannot start.

The subnet is `10.89.0.0/24`. Change it in `streamarr.network` if that range is already in use.

### Podman's socket

Two units need the container runtime socket, because they start other containers:

| Unit | Why |
|------|-----|
| `streamarr-backend` | Spawns FFmpeg transcode containers |
| `streamarr-lightrays` | Spawns the per-session game containers |

Both units ship mounting `/var/run/docker.sock`, which is the Docker path. Podman listens elsewhere, so on a Podman host point the bind at Podman's socket instead. Because the socket still lands on `/var/run/docker.sock` inside the container, nothing else changes:

```ini
# Rootful Podman
Volume=/run/podman/podman.sock:/var/run/docker.sock:rw,z

# Rootless Podman (root's own socket)
Volume=/run/user/0/podman/podman.sock:/var/run/docker.sock:rw,z
```

!!! warning "Enable the socket service first"
    The socket file only exists once `podman.socket` is running, otherwise the unit starts with an empty mount and container spawning fails at runtime:

    ```bash
    sudo systemctl enable --now podman.socket
    ```

    If Podman rejects the `:z` SELinux label on a socket, drop it. Sockets are never relabelled.

Podman's API is Docker-compatible, and the pieces Streamarr needs were checked against a Podman 5.4 socket: create, start, inspect, logs, exec and the network list all behave as expected, and the Docker API version prefix is accepted. Two behaviours differ from Docker and are worth knowing: a `logs?follow=true` request does not return its HTTP response until the first line arrives, and the Docker socket does not exist at all unless the compatibility shim (`podman-docker`) is installed. That is exactly why the bind above is needed.

The backend's **Docker Host** setting (Admin → Computing) also accepts a Podman URL, for the case where the socket is mounted somewhere other than `/var/run/docker.sock`.

## Migrations, secrets, Elasticsearch

Database migrations run as a dedicated **one-shot step** before any app process starts — app containers never race to apply DDL:

=== "Compose"
    A `migrate` service runs `alembic upgrade head` once; backend, worker, and scheduler declare `depends_on: migrate (service_completed_successfully)`.

=== "Helm"
    A `pre-install,pre-upgrade` hook Job applies migrations once per release before the Deployments roll out (`migrations.enabled`, default `true`).

=== "Quadlets"
    `streamarr-migrate.container` is a `Type=oneshot` unit; the app units order themselves `After=`/`Requires=` it.

Production Compose generates keys under `DATA_DIR/secrets` on first start. Back up that directory together with your database. Helm reads `secrets` or `secrets.existingSecret`. Quadlets use the systemd EnvironmentFile above.

!!! note "Elasticsearch is pinned to 9.2.0"
    The backend's Python client requires 9.x and refuses the handshake against an 8.x server. Every model pins **Elasticsearch 9.2.0** (`ES_IMAGE_TAG` in Compose, `elasticsearch.image.tag` in Helm, hardcoded in the quadlet).

## Service topology and ports

The production frontend listens on `127.0.0.1:3000` and proxies API and WebSocket requests. PostgreSQL, Redis, the backend, worker and scheduler stay on the internal network. Use `FRONTEND_BIND` and `FRONTEND_PORT` to change the published address. The [optional profiles](../getting-started/installation.md#optional-services) add search, gaming or downloaders. Lightrays uses the host network.

## Observability and disaster recovery

Use external monitoring services if you need longer retention. Compose ships no monitoring servers or TURN relay. See [Monitoring](../administration/monitoring.md) and [Compose updates and recovery](../getting-started/installation.md#updates-and-recovery).

Disaster recovery is a `pg_dump --format=custom` archive, and Streamarr produces them itself: the backend image ships the Postgres client tools, the nightly `scheduled_database_backup` task writes one into `STREAMARR_BACKUP_DIR` (default `/backups`, mounted from `<data>/backups` in every compose variant and a dedicated PVC in the chart), and `POST /api/backups/disaster-recovery/pg-dump` does it on demand (`GET /api/backups/disaster-recovery/status` reports availability). Restore with `pg_restore`, run the migrations, and reindex — Elasticsearch holds nothing that is not rebuildable from PostgreSQL, so it needs no separate backup. Media files are best handled by whatever your host already does (snapshots, restic, rclone), since they dwarf everything else and change slowly. This is deliberately separate from the in-app settings export described in [Maintenance & Backups](../administration/maintenance.md). For first-time setup, start with [Installation](../getting-started/installation.md).
