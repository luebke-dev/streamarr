#!/usr/bin/env bash
# Validate both installer profiles without modifying the host or starting Docker.
set -euo pipefail
source "$(dirname "$0")/install.sh"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
INSTALL_DIR="$tmp"
DATA_DIR="$tmp/data"
generate_secrets
write_env_file
test "$(stat -c %a "$tmp/.env")" = 600
for enabled in false true; do
    ENABLE_ELASTICSEARCH="$enabled"
    ENABLE_LIGHTRAYS="$enabled"
    ENABLE_SABNZBD="$enabled"
    write_docker_compose
    docker compose -f "$tmp/docker-compose.yml" config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
for name in ("elasticsearch", "lightrays", "sabnzbd"):
    assert (name in services) == (sys.argv[1] == "true"), name
for name in ("migrate", "backend", "worker", "scheduler", "frontend", "lightrays"):
    if name not in services:
        continue
    target = name if name in ("frontend", "lightrays") else "backend"
    assert services[name]["image"] == f"ghcr.io/luebke-dev/streamarr-{target}:main"
assert services["backend"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
assert services["frontend"]["volumes"][0]["target"] == "/etc/nginx/templates/default.conf.template"
assert not services["db"].get("ports")
' "$enabled"
done
cp "$SCRIPT_DIR/docker/"{docker-compose.yml,frontend.conf.template,.env.example} "$tmp/"
cp "$tmp/.env.example" "$tmp/.env"
docker compose -f "$tmp/docker-compose.yml" config -q
