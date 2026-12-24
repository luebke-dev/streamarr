# Streamarr Helm chart

> **Experimental and untested.** The offline checks render the chart. There is no verified end-to-end Kubernetes deployment. Use [Docker Compose](../../../docs/docs/getting-started/installation.md) for a regular installation.

[Administration → Advanced → Kubernetes with Helm](../../../docs/docs/administration/advanced/helm.md) covers the prerequisites, sample values, migration hook, test deployment and recovery. Review [values.yaml](values.yaml) for your revision.

## Image mapping

| Value | Published repository |
| --- | --- |
| `backend.python.image`, `worker.image` and `scheduler.image` | `ghcr.io/luebke-dev/streamarr-backend` |
| `frontend.image` | `ghcr.io/luebke-dev/streamarr-frontend` |
| `coordinator.image` | `ghcr.io/luebke-dev/streamarr-coordinator` |
| `downloaders.torrent.image` | `ghcr.io/luebke-dev/streamarr-torrent` |
| `downloaders.usenet.image` | `ghcr.io/luebke-dev/streamarr-usenet` |

The bundled Streamarr image tags include verified digests for a single preview build. To keep the same build in another registry, mirror the manifests with their original digests. Overriding a tag replaces its pin.

Each image is an object with `repository` and `tag` fields. An image-specific `registry` takes precedence over `global.imageRegistry`. A global prefix also affects infrastructure images, including PostgreSQL, Redis and nginx. Inspect the final image paths.

## Database and credentials

Set `secrets.existingSecret` to an existing Secret with `secret-key`, `coordinator-jwt-secret` and `downloader-webhook-secret`. The chart's PostgreSQL also needs `postgres-password`. For an external database, set `postgres.enabled: false` and provide `postgres.external.host`, `port`, `database`, `user` and `existingSecret.name` with its `passwordKey`. Use the read-write endpoint, for example the `-rw` Service of a CloudNativePG cluster.

The hook uses the backend Python image. Only set `migrations.enabled: false` if managing `alembic upgrade head` before workload rollout elsewhere. See the [migration template](templates/migrate-job.yaml).

## Persistence and media processing

The chart uses Kubernetes Jobs for media work. The Coordinator service account can read Pods and create, inspect and delete Jobs in the release namespace. Treat workload creation as a powerful permission. Install in a dedicated namespace with admission controls and a CNI that enforces NetworkPolicy. Media Pods receive only the required data volumes, run without a service account token and have ingress and egress blocked. Neither the Python API nor the background worker needs these permissions. The chart rejects the Docker runtime. Use Compose on Docker hosts.

| Mode | Shared storage |
| --- | --- |
| `pvc` | Use a storage class with ReadWriteMany for the shared claims. |
| `hostPath` | Mount the same storage under `<persistence.hostPath.base>/data` on all eligible nodes. |

Use `coordinator.nodeSelector` to place the runner on the node with your GPU. For DRM, set `coordinator.gpu.enabled` and check device permissions. With a vendor device plugin set the appropriate `coordinator.resources.limits`. Use one replica per registered host. See the [host guide](../../../docs/docs/administration/coordinator.md) for role assignment, codec checks and shared storage requirements.

## Optional services

- **Game streaming**. Enable `coordinator.gaming` for additional session Pods in `coordinator.k8s.sessionNamespace`. Game Pods run on the runner node with private sockets, a limited network policy and no API token. Review the [session permissions](templates/coordinator-rbac.yaml) and [host settings](values.yaml) before enabling it.
- **Usenet**. Set `downloaders.usenet.enabled`, the image and `downloaders.usenet.existingSecret`. The [deployment](templates/usenet.yaml) imports provider variables such as `USENET_HOST`, `USENET_USERNAME` and `USENET_PASSWORD` from that Secret. Keep persistent queue state at `/data` and ensure the backend and worker can read completed downloads at `/downloads`.
- **Ingress**. Check host, TLS Secret and WebSocket routing. Inspect [the template](templates/ingress.yaml) before enabling it. Public game access may also require [a relay](../../../docs/docs/getting-started/installation.md#your-own-turn-server).
