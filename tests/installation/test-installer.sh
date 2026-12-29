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
asset steam/streamarr-steam | cmp - "$deployment/docker/steam/streamarr-steam"
(
    valve_host_type() { printf 'selinux'; }
    GAMING=true
    configure_valve_profile </dev/null | grep -q 'SELinux'
    [[ $VALVE_SANDBOX == false ]]
)
INSTALL_DIR="$tmp/project"
STATE_ROOT="$tmp/data"
# Exercise the interactive defaults with no legacy service ports in the environment.
(
    unset COORDINATOR_PORT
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
# Native codec selection must reach the game host through both proxy variants.
for proxy in compose.yaml "$deployment/../images/proxy/nginx.conf"; do
    signaling=$(sed -n '/location \/api\/coordinator-ws\//,/^ *}/p' "$proxy" | sed 's/[$][$]/$/g')
    grep -Fq 'proxy_pass_request_headers off;' <<<"$signaling"
    grep -Fq 'proxy_set_header X-Streamarr-HEVC $http_x_streamarr_hevc;' <<<"$signaling"
done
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
bundled = {"ytdlp-downloader"} & services.keys()
assert set(services)==bundled | {"init","migrate","frontend","backend","worker","scheduler","db","redis",
                       "coordinator","coordinator-runtime","link-gateway","torrent-downloader","usenet-downloader"}
for name,svc in services.items():
    assert not svc.get("privileged")
    assert svc.get("network_mode") != "host"
    assert not svc.get("profiles")
    assert any("docker.sock" in v["target"] for v in svc.get("volumes",[])) == (name == "coordinator-runtime")
    if name == "coordinator":
        assert svc["cap_drop"]==["ALL"] and set(svc["cap_add"])=={"CHOWN","DAC_OVERRIDE"}
    if name == "coordinator-runtime":
        assert svc["network_mode"]=="none" and svc["read_only"]
        assert svc["cap_drop"]==["ALL"] and not svc.get("cap_add")
        assert "COORDINATOR_JWT_SECRET" not in svc["environment"] and not svc.get("secrets")
        assert not {"/keys","/run/secrets","/state/coordinator"}.intersection(v["target"] for v in svc["volumes"])
    if name not in ("init","migrate"):
        assert svc["healthcheck"],name
    if name != "frontend":
        assert not svc.get("ports"),name
revisions = set()
for name in ("backend", "frontend", "worker", "scheduler", "migrate", "init", "coordinator", "torrent-downloader", "usenet-downloader", *bundled):
    match = re.fullmatch(r".+:sha-([0-9a-f]{40})@sha256:[0-9a-f]{64}", services[name]["image"])
    assert match, name
    revisions.add(match[1])
assert len(revisions) == 1, revisions
assert all(re.search(r"@sha256:[0-9a-f]{64}$", svc["image"]) for svc in services.values())
assert services["backend"]["environment"]["COORDINATOR_URL"]=="http://coordinator:8009"
assert services["coordinator"]["environment"]["COORDINATOR_GAME_CONTAINERS"]=="0"
assert services["coordinator"]["environment"]["COORDINATOR_MEDIA_ENABLED"]=="1"
assert services["backend"]["environment"]["STREAMARR_MEDIA_PROXY"]=="nginx"
for target in ["/library","/temp","/cache","/usenet-downloads","/torrent-downloads","/ytdlp-downloads"]:
    def mount(service):
        return next(v for v in services[service]["volumes"] if v["target"]==target)
    assert mount("backend")["source"]==mount("coordinator")["source"]==mount("coordinator-runtime")["source"]
    assert mount("coordinator-runtime")["read_only"]
    assert bool(mount("coordinator").get("read_only"))==(target not in ["/temp","/cache"])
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
for name in ("backend","migrate","init","frontend","coordinator","worker","scheduler","torrent-downloader","usenet-downloader", *({"ytdlp-downloader"} & services.keys())):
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
printf "UNRELATED_TEST_SECRET=canary\nUSENET_PASSWORD=canary\nCOORDINATOR_TURN_PASSWORD=canary\n" >>.env
docker compose config --services | sort >actual
expected=(init frontend backend db redis scheduler worker migrate elasticsearch coordinator coordinator-runtime link-gateway usenet-downloader torrent-downloader)
if grep -q '^  ytdlp-downloader:' compose.yaml; then expected+=(ytdlp-downloader); fi
printf '%s\n' "${expected[@]}" | sort | diff -u - actual
docker compose --profile '*' config --format json | python3 -c '
import json,sys
services=json.load(sys.stdin)["services"]
assert {"coturn","prometheus","grafana","sabnzbd","deluge"}.isdisjoint(services)
for name in ("backend","worker","coordinator"):
    assert not {"/downloads","/incomplete"}.intersection(v["target"] for v in services[name]["volumes"])
for name in ("torrent-downloader","usenet-downloader", *({"ytdlp-downloader"} & services.keys())):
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
runner=services["coordinator"]
assert runner["environment"]["COORDINATOR_RUNTIME"]=="docker"
assert runner["environment"]["LD_LIBRARY_PATH"]=="/usr/local/lib"
engine=services["coordinator-runtime"]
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
runner=services["coordinator"]
assert runner["network_mode"]=="host"
assert not runner.get("privileged")
engine=services["coordinator-runtime"]
assert engine["network_mode"]=="none" and not engine.get("ports")
assert engine["environment"]["COORDINATOR_GAME_CONTAINERS"]=="1"
assert engine["environment"]["COORDINATOR_ALLOWED_MOUNT_PREFIXES"]==runner["environment"]["COORDINATOR_ALLOWED_MOUNT_PREFIXES"]
assert any(v["target"]=="/var/run/docker.sock" for v in engine["volumes"])
assert runner["environment"]["COORDINATOR_ALLOWED_MOUNT_PREFIXES"].endswith("/library/games")
assert services["backend"]["environment"]["COORDINATOR_URL"]=="http://host.docker.internal:8009"
for name,svc in services.items():
    if name!="coordinator-runtime":
        assert not any(v["target"]=="/var/run/docker.sock" for v in svc.get("volumes",[]))
assert services["backend"]["environment"]["REDIS_URL"]
'
docker compose -f runner.yaml -f runner-gaming.yaml config --format json | python3 -c '
import json, sys, os
services=json.load(sys.stdin)["services"]
assert set(services)=={"coordinator","coordinator-runtime"}
runner=services["coordinator"]
assert not runner.get("ports") and runner["network_mode"]=="host"
assert runner["environment"]["LD_LIBRARY_PATH"]=="/usr/local/lib"
assert runner["environment"]["COORDINATOR_API_BIND_ADDR"]=="127.0.0.1"
assert runner["environment"]["COORDINATOR_GAME_CONTAINERS"]=="1"
mounts = {m["target"]: m["source"] for m in runner["volumes"]}
assert mounts["/run/coordinator"] == os.path.join(os.getcwd(), "runner-runtime")
assert mounts["/state/coordinator"] == os.path.join(os.getcwd(), "runner-state")
assert mounts["/state/coordinator/apps_state"].endswith("/coordinator/state/apps_state")
assert "/var/run/docker.sock" not in mounts
runtime=services["coordinator-runtime"]
assert runtime["network_mode"]=="none" and runtime["image"]==runner["image"]
assert runtime["environment"]["COORDINATOR_GAME_CONTAINERS"]=="1"
roots = {m["target"]: m["source"] for m in runtime["volumes"]}
for key in ("/run/coordinator","/state/coordinator/apps_state","/run/streamarr-runtime"):
    assert roots[key]==mounts[key]
assert "/var/run/docker.sock" in roots and not runtime.get("secrets")
'
echo 'Standalone, installer, service isolation and hardware overrides passed'
bash "$here/test-guided-install.sh" "$tmp/streamarr.sh" "$tmp"
bash "$here/test-manager.sh" "$tmp/streamarr.sh" "$tmp"
if [[ ${STREAMARR_TEST_HTTPS:-} == 1 ]]; then
    bash "$here/test-guided-https.sh" "$tmp/guided"
fi
