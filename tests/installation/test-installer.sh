#!/usr/bin/env bash
# Validate the public tool and the standalone artifact. Live TLS probes are opt-in.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
deployment="$here/../../deployment"
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT
unset COMPOSE_FILE COMPOSE_PROFILES IMAGE_TAG COMPOSE_ENV_FILES COMPOSE_PROJECT_NAME
bash "$deployment/streamarr.sh" --bundle > "$tmp/streamarr.sh"
bash -n "$tmp/streamarr.sh"
# shellcheck source=../../deployment/streamarr.sh
source "$tmp/streamarr.sh"
INSTALL_DIR="$tmp/project"
STATE_ROOT="$tmp/data"
# Exercise the interactive defaults with no legacy service ports in the environment.
(
    unset LIGHTRAYS_PORT
    configure < <(printf '\n%.0s' {1..32}) >/dev/null 2>&1
    validate_configuration
    [[ $GAMING == false && $PROXY_MODE == local && ${#nodes[@]} == 0 ]]
    for invalid in 0 65536 abc; do
        if (WEB_PORT=$invalid; validate_configuration) >/dev/null 2>&1; then
            echo "Installer accepted invalid port $invalid" >&2
            exit 1
        fi
    done
)
mkdir "$INSTALL_DIR"
write_docker_compose
cd "$INSTALL_DIR"
cmp compose.yaml "$deployment/docker/docker-compose.yml"
cmp streamarr.sh "$tmp/streamarr.sh"
# A tagged release embeds the freshly signed pins instead of the preview.
mkdir "$tmp/tag"
for file in compose.yaml runner.yaml; do
    sed 's/sha-[a-f0-9]\{40\}@sha256:/release-fixture@sha256:/g' "$file" > "$tmp/tag/$file"
done
bash "$deployment/streamarr.sh" --bundle "$tmp/tag" > "$tmp/tag/streamarr.sh"
(
    # shellcheck source=../../deployment/streamarr.sh
    source "$tmp/tag/streamarr.sh"
    asset docker-compose.yml | cmp - "$tmp/tag/compose.yaml"
    asset runner.yaml | cmp - "$tmp/tag/runner.yaml"
    grep -q release-fixture "$tmp/tag/streamarr.sh"
)
for file in gaming.yaml runner.yaml runner-gaming.yaml; do cmp "$file" "$deployment/docker/$file"; done
[ "$(grep -c '^[A-Z_]*=' "$deployment/docker/.env.example")" = 4 ]
test ! -f .env
docker compose config --format json | python3 -c '
import json,re,sys
services=json.load(sys.stdin)["services"]
assert set(services)=={"init","migrate","frontend","backend","worker","scheduler","db","redis",
                       "lightrays","lightrays-runtime","link-gateway","torrent-downloader","usenet-downloader"}
for name,svc in services.items():
    assert not svc.get("privileged")
    assert svc.get("network_mode") != "host"
    assert not svc.get("profiles")
    assert any("docker.sock" in v["target"] for v in svc.get("volumes",[])) == (name == "lightrays-runtime")
    if name == "lightrays":
        assert svc["cap_drop"]==["ALL"] and set(svc["cap_add"])=={"CHOWN","DAC_OVERRIDE"}
    if name == "lightrays-runtime":
        assert svc["network_mode"]=="none" and svc["read_only"]
        assert svc["cap_drop"]==["ALL"] and not svc.get("cap_add")
        assert "LIGHTRAYS_JWT_SECRET" not in svc["environment"] and not svc.get("secrets")
        assert not {"/keys","/run/secrets","/state/lightrays"}.intersection(v["target"] for v in svc["volumes"])
    if name not in ("init","migrate"):
        assert svc["healthcheck"],name
    if name != "frontend":
        assert not svc.get("ports"),name
revisions = set()
for name in ("backend", "frontend", "worker", "scheduler", "migrate", "init", "lightrays", "torrent-downloader", "usenet-downloader"):
    match = re.fullmatch(r".+:sha-([0-9a-f]{40})@sha256:[0-9a-f]{64}", services[name]["image"])
    assert match, name
    revisions.add(match[1])
assert len(revisions) == 1, revisions
assert all(re.search(r"@sha256:[0-9a-f]{64}$", svc["image"]) for svc in services.values())
assert services["backend"]["environment"]["LIGHTRAYS_URL"]=="http://lightrays:8009"
assert services["lightrays"]["environment"]["LIGHTRAYS_GAME_CONTAINERS"]=="0"
assert services["lightrays"]["environment"]["LIGHTRAYS_MEDIA_ENABLED"]=="1"
assert services["backend"]["environment"]["STREAMARR_MEDIA_PROXY"]=="nginx"
for target in ["/library","/temp","/cache","/usenet-downloads","/torrent-downloads"]:
    def mount(service):
        return next(v for v in services[service]["volumes"] if v["target"]==target)
    assert mount("backend")["source"]==mount("lightrays")["source"]==mount("lightrays-runtime")["source"]
    assert mount("lightrays-runtime")["read_only"]
    assert bool(mount("lightrays").get("read_only"))==(target not in ["/temp","/cache"])
assert services["torrent-downloader"]["environment"]["ENABLE_DHT"]=="false"
def providers(svc):
    return [v for v in svc.get("volumes",[]) if v["target"]=="/run/streamarr-nntp"]
assert {n for n,s in services.items() if providers(s)}=={"backend","usenet-downloader"}
assert not providers(services["backend"])[0].get("read_only")
assert providers(services["usenet-downloader"])[0]["read_only"]
assert providers(services["backend"])[0]["source"]==providers(services["usenet-downloader"])[0]["source"]
assert services["frontend"]["ports"][0]["host_ip"]=="127.0.0.1"
assert services["backend"]["depends_on"]["migrate"]["condition"]=="service_completed_successfully"
assert services["db"]["depends_on"]["init"]["condition"]=="service_completed_successfully"
assert services["frontend"]["depends_on"]["backend"]["condition"]=="service_healthy"
'
IMAGE_TAG=beta docker compose --profile "*" config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
for name in ("backend","migrate","init","frontend","lightrays","worker","scheduler","torrent-downloader","usenet-downloader"):
    assert services[name]["image"].endswith(":beta"),name
'
write_env_file
test "$(wc -l <.env)" = 3
mv .env minimal.env
ENABLE_ELASTICSEARCH=true
write_env_file
test "$(stat -c %a .env)" = 600
if grep -q '^IMAGE_TAG=' .env; then
    echo "The installer must preserve the Compose image pins" >&2
    exit 1
fi
if (write_env_file) >/dev/null 2>&1; then exit 1; fi
printf "UNRELATED_TEST_SECRET=canary\nUSENET_PASSWORD=canary\nLIGHTRAYS_TURN_PASSWORD=canary\n" >>.env
docker compose config --services | sort >actual
printf '%s\n' init frontend backend db redis scheduler worker migrate elasticsearch lightrays lightrays-runtime link-gateway usenet-downloader torrent-downloader | sort | diff -u - actual
docker compose --profile '*' config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
assert {"coturn","prometheus","grafana","sabnzbd","deluge"}.isdisjoint(services)
for name in ("backend","worker","lightrays"):
    assert not {"/downloads","/incomplete"}.intersection(v["target"] for v in services[name]["volumes"])
for name in ("torrent-downloader","usenet-downloader"):
    assert name in services
    state = next(v for v in services[name]["volumes"] if v["target"] == "/data")
    assert state["type"] == "bind" and state["source"].endswith("/"+name.split("-")[0]+"/data")
for svc in services.values():
    assert "canary" not in str(svc.get("environment", {}))
    assert not svc.get("env_file")
    for port in svc.get("ports",[]):
        assert port["host_ip"]=="127.0.0.1"
'
docker compose -f compose.yaml config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
runner=services["lightrays"]
assert runner["environment"]["LIGHTRAYS_RUNTIME"]=="docker"
assert runner["environment"]["LD_LIBRARY_PATH"]=="/usr/local/lib"
engine=services["lightrays-runtime"]
assert engine["image"]==runner["image"]
assert any(v["target"]=="/var/run/docker.sock" for v in engine["volumes"])
assert all(v["target"]!="/var/run/docker.sock" for v in runner["volumes"])
def control(service):
    return next(v for v in service["volumes"] if v["target"]=="/run/streamarr-runtime")
assert control(engine)["source"]==control(runner)["source"]
assert control(runner)["read_only"] and not control(engine).get("read_only")
for name in ("backend","worker"):
    targets={v["target"] for v in services[name]["volumes"]}
    assert {"/library","/keys"} <= targets
    assert "/var/run/docker.sock" not in targets
    assert services[name]["environment"]["REDIS_URL"]
'
docker compose -f compose.yaml -f gaming.yaml config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
runner=services["lightrays"]
assert runner["network_mode"]=="host"
assert not runner.get("privileged")
engine=services["lightrays-runtime"]
assert engine["network_mode"]=="none" and not engine.get("ports")
assert engine["environment"]["LIGHTRAYS_GAME_CONTAINERS"]=="1"
assert engine["environment"]["LIGHTRAYS_ALLOWED_MOUNT_PREFIXES"]==runner["environment"]["LIGHTRAYS_ALLOWED_MOUNT_PREFIXES"]
assert any(v["target"]=="/var/run/docker.sock" for v in engine["volumes"])
assert runner["environment"]["LIGHTRAYS_ALLOWED_MOUNT_PREFIXES"].endswith("/library/games")
assert services["backend"]["environment"]["LIGHTRAYS_URL"]=="http://host.docker.internal:8009"
for name,svc in services.items():
    if name!="lightrays-runtime":
        assert not any(v["target"]=="/var/run/docker.sock" for v in svc.get("volumes",[]))
assert services["backend"]["environment"]["REDIS_URL"]
'
docker compose -f runner.yaml -f runner-gaming.yaml config --format json | python3 -c '
import json, sys, os
services=json.load(sys.stdin)["services"]
assert set(services)=={"lightrays","lightrays-runtime"}
runner=services["lightrays"]
assert not runner.get("ports") and runner["network_mode"]=="host"
assert runner["environment"]["LD_LIBRARY_PATH"]=="/usr/local/lib"
assert runner["environment"]["LIGHTRAYS_API_BIND_ADDR"]=="127.0.0.1"
assert runner["environment"]["LIGHTRAYS_GAME_CONTAINERS"]=="1"
mounts = {m["target"]: m["source"] for m in runner["volumes"]}
assert mounts["/run/lightrays"] == os.path.join(os.getcwd(), "runner-runtime")
assert mounts["/state/lightrays"] == os.path.join(os.getcwd(), "runner-state")
assert mounts["/state/lightrays/apps_state"].endswith("/lightrays/state/apps_state")
assert "/var/run/docker.sock" not in mounts
runtime=services["lightrays-runtime"]
assert runtime["network_mode"]=="none" and runtime["image"]==runner["image"]
assert runtime["environment"]["LIGHTRAYS_GAME_CONTAINERS"]=="1"
roots = {m["target"]: m["source"] for m in runtime["volumes"]}
for key in ("/run/lightrays","/state/lightrays/apps_state","/run/streamarr-runtime"):
    assert roots[key]==mounts[key]
assert "/var/run/docker.sock" in roots and not runtime.get("secrets")
'
echo 'Standalone, installer, service isolation and hardware overrides passed'
bash "$here/test-guided-install.sh" "$tmp/streamarr.sh" "$tmp"
bash "$here/test-manager.sh" "$tmp/streamarr.sh" "$tmp"
if [[ ${STREAMARR_TEST_HTTPS:-} == 1 ]]; then
    bash "$here/test-guided-https.sh" "$tmp/guided"
fi
