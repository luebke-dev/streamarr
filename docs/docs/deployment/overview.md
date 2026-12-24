---
description: Compare Streamarr Compose profiles and the Helm chart. Plan a safe database migration, storage, network access and recovery before upgrading.
---

# Deployment options

The [guided setup on Linux](../getting-started/installation.md) configures Docker Compose. See [access and ports](../getting-started/installation.md#access-and-ports) for proxy and certificate choices. The repository's `compose.yaml` includes the same production file as the standalone download. [`compose.dev.yaml`](../developer-guide/overview.md#running-the-full-stack) is the source-build stack.

| Deployment | Best fit | Before you start |
| --- | --- | --- |
| Compose | One Linux server | Choose a persistent data directory. Enable extra services only when needed. |
| [Helm](../administration/advanced/helm.md) | Isolated test cluster only | Experimental and untested. Prepare a database and Secrets for the migration hook. |

## Service topology and ports

The production Compose frontend publishes `127.0.0.1:3000` and proxies API and WebSocket traffic. The backend, PostgreSQL, Redis, worker and scheduler stay on the internal network. Set `FRONTEND_BIND` and `FRONTEND_PORT` to change the published address. For a remote reverse proxy, forward WebSocket upgrades as well as HTTP requests.

[Included services](../getting-started/installation.md#included-services) run on the private Compose network. Coordinator, the Link gateway, Usenet and Torrent start by default. Only the local [launch service](../administration/coordinator.md#docker-permissions) has Docker access. The [gaming override](../getting-started/installation.md#game-containers) gives the streaming service host networking. Review the [runner's network requirements](../administration/game-streaming.md) before launching games.

Upgrading an older stack? Remove `monitoring` from the profile list. Compose no longer manages coturn, Prometheus or Grafana. Confirm external relay connectivity and preserve monitoring data before retiring any older services.

## Kubernetes (Helm)

The [experimental Helm deployment](../administration/advanced/helm.md) is untested on a cluster. See **Administration → Advanced** for the database prerequisites, values example, rendering checks and test deployment.

## Migrations, secrets, Elasticsearch

| Platform | Migration owner | Secret source |
| --- | --- | --- |
| Compose | `migrate` runs Alembic after database readiness. API, worker and scheduler wait for success. | `DATA_DIR/secrets` |
| Helm | Migration Job when `migrations.enabled` is true | Kubernetes Secrets |

With production Compose, PostgreSQL serves search unless you enable `search`. The optional Elasticsearch service defaults to 9.2.0. Check compatibility before overriding `ES_IMAGE_TAG`.

## Observability and disaster recovery

[Monitoring](../administration/monitoring.md) covers the built-in tools and external metrics. Keep a [deployment snapshot](../administration/updates.md) with the database and keys. Include media, game state, user files and any custom mounts in a separate backup. A [Link backup](../administration/link.md#backups-via-link) contains a database dump only.
