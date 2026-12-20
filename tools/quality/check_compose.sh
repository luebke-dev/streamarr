#!/usr/bin/env bash
# Parse only. No local .env, Docker daemon or containers are needed.
set -euo pipefail
export LIGHTRAYS_HOST_STATE_DIR=/test/state LIGHTRAYS_HOST_XDG_RUNTIME_DIR=/test/runtime
export LIGHTRAYS_TURN_SERVER=validation
export LIGHTRAYS_TURN_USERNAME=validation LIGHTRAYS_TURN_PASSWORD=validation
export POSTGRES_PASSWORD=validation SECRET_KEY=validation LIGHTRAYS_JWT_SECRET=validation
export DOWNLOADER_WEBHOOK_SECRET=validation DATA_DIR=/test/data DOCKER_GID=100
compose_check() {
  docker compose --env-file /dev/null --profile '*' "$@" config --no-env-resolution --quiet
}
compose_check -f compose.yaml
compose_check -f compose.dev.yaml
compose_check -f deployment/docker/docker-compose.yml
compose_check -f deployment/docker/docker-compose.yml -f deployment/docker/transcoding.yaml
for file in compose.yaml compose.dev.yaml deployment/docker/docker-compose.yml; do
  docker compose --env-file /dev/null --profile '*' -f "$file" config --no-env-resolution --services |
    python3 -c 'import sys
bundled = {"coturn", "grafana", "prometheus"}.intersection(sys.stdin.read().splitlines())
if bundled:
    raise SystemExit(f"Unexpected infrastructure services: {sorted(bundled)}")'
done
