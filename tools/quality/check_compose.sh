#!/usr/bin/env bash
# Parse only. No local .env, Docker daemon or containers are needed.
set -euo pipefail
export LIGHTRAYS_HOST_STATE_DIR=/test/state LIGHTRAYS_HOST_XDG_RUNTIME_DIR=/test/runtime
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
  docker compose --env-file /dev/null --profile '*' -f "$file" config --no-env-resolution --format json |
    python3 -c 'import json, sys
services = json.load(sys.stdin)["services"]
bundled = {"coturn", "grafana", "prometheus"}.intersection(services)
if bundled:
    raise SystemExit(f"Unexpected infrastructure services: {sorted(bundled)}")
runner = services["lightrays"]
env = runner["environment"]
blocked = ("LIGHTRAYS_TURN_", "LIGHTRAYS_STUN_", "LIGHTRAYS_GOW_IMAGE", "LIGHTRAYS_MAX_SESSIONS",
           "LIGHTRAYS_SESSION_TIMEOUT_", "LIGHTRAYS_RECONNECT_", "LIGHTRAYS_TWITCH_", "LIGHTRAYS_WS_TICKET_")
if runner.get("env_file") or any(key.startswith(blocked) for key in env):
    raise SystemExit("Pass only deployment settings to Lightrays")
if not any(v["target"] == env["LIGHTRAYS_STATE_DIR"] and not v.get("read_only") for v in runner["volumes"]):
    raise SystemExit("Lightrays requires persistent writable state")'
done
