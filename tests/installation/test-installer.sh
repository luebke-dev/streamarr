#!/usr/bin/env bash
# Validate the standalone artifact and the installer without starting services.
set -euo pipefail
source "$(dirname "$0")/../../deployment/install.sh"
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT
INSTALL_DIR=$tmp
DATA_DIR=$tmp/data
write_docker_compose
cmp "$tmp/docker-compose.yml" "$SCRIPT_DIR/docker/docker-compose.yml"
cd "$tmp"
unset COMPOSE_FILE COMPOSE_PROFILES IMAGE_TAG CHROMAPRINT_IMAGE
docker compose config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
assert set(services)=={"init","migrate","frontend","backend","worker","scheduler","db","redis"}
for name,svc in services.items():
    assert not svc.get("privileged")
    assert not any("docker.sock" in v["target"] for v in svc.get("volumes",[]))
    if name not in ("init","migrate"):
        assert svc["healthcheck"],name
    if name != "frontend":
        assert not svc.get("ports"),name
for name in ("backend", "frontend", "worker", "scheduler", "migrate"):
    assert services[name]["image"].endswith(":main"), name
assert services["worker"]["environment"]["CHROMAPRINT_IMAGE"].endswith(":main")
assert services["frontend"]["ports"][0]["host_ip"]=="127.0.0.1"
assert services["backend"]["depends_on"]["migrate"]["condition"]=="service_completed_successfully"
assert services["db"]["depends_on"]["init"]["condition"]=="service_completed_successfully"
assert services["frontend"]["depends_on"]["backend"]["condition"]=="service_healthy"
'
IMAGE_TAG=beta docker compose --profile "*" config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
for name in ("backend","migrate","frontend","lightrays","worker","scheduler","spotdl","torrent-downloader","usenet-downloader"):
    assert services[name]["image"].endswith(":beta"),name
assert services["worker"]["environment"]["CHROMAPRINT_IMAGE"].endswith(":beta")
'
ENABLE_ELASTICSEARCH=true
ENABLE_LIGHTRAYS=true
ENABLE_SABNZBD=true
write_env_file
test "$(stat -c %a .env)" = 600
grep -qx "IMAGE_TAG=main" .env
if (write_env_file) >/dev/null 2>&1; then exit 1; fi
docker compose config --services | sort >actual
printf '%s\n' init frontend backend db redis scheduler worker migrate elasticsearch lightrays sabnzbd | sort | diff -u - actual
docker compose --profile '*' config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
assert {"coturn","prometheus","grafana"}.isdisjoint(services)
for name in ("torrent-downloader","usenet-downloader","spotdl"):
    assert name in services
    if name != "spotdl":
        state = next(v for v in services[name]["volumes"] if v["target"] == "/data")
        assert state["type"] == "bind" and state["source"].endswith("/"+name.split("-")[0]+"/data")
for svc in services.values():
    for port in svc.get("ports",[]):
        assert port["host_ip"]=="127.0.0.1"
'
DOCKER_GID=998 docker compose -f docker-compose.yml -f "$SCRIPT_DIR/docker/transcoding.yaml" config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
for name in ("backend","worker"):
    targets={v["target"] for v in services[name]["volumes"]}
    assert {"/var/run/docker.sock","/library","/keys"} <= targets
    assert services[name]["environment"]["REDIS_URL"]
'
echo 'Standalone, installer, optional profiles and transcoding override passed'
