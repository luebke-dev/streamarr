---
description: Review the experimental, untested Streamarr Helm deployment in an isolated Kubernetes environment. Prepare storage, database access and credentials before the migration hook.
---

# Kubernetes with Helm

!!! warning "Experimental and untested"
    Streamarr has **not been tested end to end on Kubernetes**. CI checks the chart syntax and rendered manifests. We have not verified a working cluster install, upgrades or recovery. Use an isolated test cluster with disposable data. For a working server, follow the [guided Docker Compose setup](../../getting-started/installation.md).

## Prepare the cluster

Work from the root of a Streamarr checkout. Review the [chart values](https://github.com/luebke-dev/streamarr/blob/main/deployment/helm/streamarr/values.yaml) at the revision you intend to try. Start with one private namespace, an external test database, no ingress and no game sessions.

1. Choose a test context and prepare the `streamarr` namespace. Use a storage class that supports the requested access modes and sizes. The default library claim alone requests 1 TiB. Review capacity, reclaim policies and the [Coordinator permissions](https://github.com/luebke-dev/streamarr/blob/main/deployment/helm/streamarr/templates/coordinator-rbac.yaml) before creating workloads.
2. Provide an empty PostgreSQL database and a role allowed to migrate its schema. The migration Job needs a reachable read-write endpoint, cluster DNS, network access and image pull credentials before installation.
3. Create two Secrets in the namespace using your normal secret manager. The example uses `streamarr-keys` with `secret-key`, `coordinator-jwt-secret` and `downloader-webhook-secret`, plus `streamarr-database` with `password`. Keep credentials out of values files, shell history and rendered logs.

### Database migrations

The migration Job is a Helm [pre-install and pre-upgrade hook](https://helm.sh/docs/topics/charts_hooks/). On the first install it runs before the release creates ordinary resources. A database or Secret created by the same release can therefore arrive too late. For chart-managed PostgreSQL, plan a separate bootstrap and include `postgres-password` in the application Secret. Set `migrations.enabled=false` only if another step runs `alembic upgrade head` before the application starts.

## Render locally

Replace the example database address and Secret references. The example keeps both the torrent HTTP and UDP ports internal. In this chart, choosing a DHT NodePort changes the [Service type](https://kubernetes.io/docs/concepts/services-networking/service/#type-nodeport) for the entire torrent Service.

```yaml title="my-values.yaml"
secrets:
  existingSecret: streamarr-keys
postgres:
  enabled: false
  external:
    host: database.example.org
    port: 5432
    database: streamarr
    user: streamarr
    existingSecret:
      name: streamarr-database
      passwordKey: password
downloaders:
  torrent:
    service:
      dhtNodePort: 0
```

```bash
helm lint ./deployment/helm/streamarr -f my-values.yaml
helm template streamarr ./deployment/helm/streamarr \
  --namespace streamarr -f my-values.yaml
```

Check each image name and digest, Service, Secret reference, PVC and hook. With the default registry settings, Streamarr images use `ghcr.io/luebke-dev`. A global registry override also applies to infrastructure images. Treat rendered manifests as private.

## Try a deployment

Only continue after reviewing the rendered output and verifying your isolated context. Replace `streamarr-lab` with its actual name. The [Helm command](https://helm.sh/docs/helm/helm_upgrade/) creates or updates resources and can migrate the target database.

```bash
helm upgrade --install streamarr ./deployment/helm/streamarr \
  --kube-context streamarr-lab --namespace streamarr \
  -f my-values.yaml --wait --timeout 15m
kubectl --context streamarr-lab -n streamarr get jobs,pods,services,pvc
```

Check that the migration Job completed, the claims are bound and the application pods are ready. Keep the frontend private. In one terminal, run the port forward below. In another private terminal, request the first-admin key.

```bash
kubectl --context streamarr-lab -n streamarr port-forward service/streamarr-frontend 3000:3000
```

```bash
kubectl --context streamarr-lab -n streamarr exec deployment/streamarr-backend-python -- \
  /app/.venv/bin/python -m streamarr.runtime.setup_key
```

Try [first-time setup](../../getting-started/quick-start.md) at [localhost:3000/install](http://localhost:3000/install). Verify the UI, API and WebSocket paths, a scan, direct playback and a transcode. Check persistence after a pod restart. If you add ingress, review TLS and path routing for the frontend and API together.

## Workload placement

- **Storage**. Use ReadWriteMany claims for data shared across nodes. With `hostPath`, ensure every component can reach the same data at the same paths. Check the mounts in spawned Jobs as well.
- **Media**. The chart uses Kubernetes Jobs for [Coordinator](../coordinator.md) media work. Its service account can create workloads. Use a dedicated namespace, admission controls and a network plugin that enforces NetworkPolicy. Review `coordinator.nodeSelector`, `coordinator.gpu.enabled` and vendor device limits for GPU access.
- **Gaming**. Enabling `coordinator.gaming` adds session permissions in `coordinator.k8s.sessionNamespace`. Place game pods on the compositor node and check socket mounts before testing [game streaming](../game-streaming.md).
- **Launcher detection**. Make the same [launcher images](../game-streaming.md#build-the-launcher-images) available to the container runtime on each eligible node. Both the API and Coordinator need the same storage at `coordinator.hostStateDir`. The API mounts only the inventory subdirectory read-only. Reserve supplemental group `61004` for these reports and verify permissions on the shared filesystem.
- **Usenet**. Enabling `downloaders.usenet.enabled` requires an NNTP provider Secret in `downloaders.usenet.existingSecret`. Check queue persistence and access to completed files from the backend and worker.

## Upgrades and recovery

Before an upgrade, capture the database, keys, values and persistent data and rehearse a restore in a separate namespace with a separate database. A Helm rollback changes Kubernetes resources. It cannot reverse a schema migration. See [updates and recovery](../updates.md#database-migrations) for the migration order.
