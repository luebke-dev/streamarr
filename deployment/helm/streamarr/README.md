# Streamarr Helm chart

The [deployment guide](../../../docs/docs/deployment/overview.md#kubernetes-helm) contains a minimal example for an existing PostgreSQL database. The chart is intended for administrators who manage images, credentials, placement and storage. For a single Linux host, see [Compose installation](../../../docs/docs/getting-started/installation.md).

## Quick start

Work from the repository root. Start with the guide's `my-values.yaml` and review [values.yaml](values.yaml) for each service. Keep passwords in Kubernetes Secrets. Do not put credential values in a Helm command or a committed values file.

1. Prepare the namespace, application Secret, database and database password Secret. The migration Job is a **pre-install and pre-upgrade hook**. On a first install, ordinary resources from the same release are unavailable at that point. A chart-managed database needs a separate bootstrap and migration plan before workloads start.
2. Select images and versions. Several defaults expect local names or legacy registries. With an empty `global.imageRegistry`, use the complete repository names in the table below. Set a published tag for each. Check the image pull secrets in the target namespace.
3. Review storage, resource limits, access to the game host, and ingress. Choose a valid DHT NodePort or set `downloaders.torrent.service.dhtNodePort` to `0` to keep it internal.
4. Render the chart locally and review the Job, Secrets references, image names, volumes and services. Avoid sending rendered manifests containing secrets to shared logs.

```sh
helm lint ./deployment/helm/streamarr -f my-values.yaml
helm template streamarr ./deployment/helm/streamarr \
  --namespace streamarr -f my-values.yaml
```

Once the prerequisites are in place, use the reviewed values for the target cluster.

```sh
helm upgrade --install streamarr ./deployment/helm/streamarr \
  --namespace streamarr -f my-values.yaml --wait
```

Back up the database and application keys before upgrading. An application rollback does not undo a schema migration.

## Image mapping

| Value | Published repository |
| --- | --- |
| `backend.python.image`, `worker.image` and `scheduler.image` | `ghcr.io/luebke-dev/streamarr-backend` |
| `frontend.image` | `ghcr.io/luebke-dev/streamarr-frontend` |
| `lightrays.image` | `ghcr.io/luebke-dev/streamarr-lightrays` |
| `downloaders.torrent.image` | `ghcr.io/luebke-dev/streamarr-torrent` |
| `downloaders.usenet.image` | `ghcr.io/luebke-dev/streamarr-usenet` |

The bundled Streamarr image tags include verified digests for a single preview build. To keep the same build in another registry, mirror the manifests with their original digests. Overriding a tag replaces its pin.

Each image is an object with `repository` and `tag` fields. An image-specific `registry` takes precedence over `global.imageRegistry`. A global prefix also affects infrastructure images, including PostgreSQL, Redis and nginx. Inspect the final image paths.

## Database and credentials

Set `secrets.existingSecret` to an existing Secret with `secret-key`, `lightrays-jwt-secret` and `downloader-webhook-secret`. The chart's PostgreSQL also needs `postgres-password`. For an external database, set `postgres.enabled: false` and provide `postgres.external.host`, `port`, `database`, `user` and `existingSecret.name` with its `passwordKey`. Use the read-write endpoint, for example the `-rw` Service of a CloudNativePG cluster.

The hook uses the backend Python image. Only set `migrations.enabled: false` if managing `alembic upgrade head` before workload rollout elsewhere. See the [migration template](templates/migrate-job.yaml).

## Persistence and media processing

The chart uses Kubernetes Jobs for media work. The Lightrays service account can read Pods and create, inspect and delete Jobs in the release namespace. Treat workload creation as a powerful permission. Install in a dedicated namespace with admission controls and a CNI that enforces NetworkPolicy. Media Pods receive only the required data volumes, run without a service account token and have ingress and egress blocked. Neither the Python API nor the background worker needs these permissions. The chart rejects the Docker runtime. Use Compose on Docker hosts.

| Mode | Shared storage |
| --- | --- |
| `pvc` | Use a storage class with ReadWriteMany for the shared claims. |
| `hostPath` | Mount the same storage under `<persistence.hostPath.base>/data` on all eligible nodes. |

Use `lightrays.nodeSelector` to place the runner on the node with your GPU. For DRM, set `lightrays.gpu.enabled` and check device permissions. With a vendor device plugin set the appropriate `lightrays.resources.limits`. Use one replica per registered host. See the [host guide](../../../docs/docs/administration/lightrays.md) for role assignment, codec checks and shared storage requirements.

## Optional services

- **Game streaming**. Enable `lightrays.gaming` for additional session Pods in `lightrays.k8s.sessionNamespace`. Game Pods run on the runner node with private sockets, a limited network policy and no API token. Review the [session permissions](templates/lightrays-rbac.yaml) and [host settings](values.yaml) before enabling it.
- **Usenet**. Set `downloaders.usenet.enabled`, the image and `downloaders.usenet.existingSecret`. The [deployment](templates/usenet.yaml) imports provider variables such as `USENET_HOST`, `USENET_USERNAME` and `USENET_PASSWORD` from that Secret. Keep persistent queue state at `/data` and ensure the backend and worker can read completed downloads at `/downloads`.
- **Ingress**. Check host, TLS Secret and WebSocket routing. Inspect [the template](templates/ingress.yaml) before enabling it. Public game access may also require [a relay](../../../docs/docs/getting-started/installation.md#your-own-turn-server).
