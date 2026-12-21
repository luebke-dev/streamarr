#!/usr/bin/env bash
# Parse only. No local .env, Docker daemon or containers are needed.
set -euo pipefail
export LIGHTRAYS_HOST_STATE_DIR=/test/state LIGHTRAYS_HOST_XDG_RUNTIME_DIR=/test/runtime
export POSTGRES_PASSWORD=validation SECRET_KEY=validation LIGHTRAYS_JWT_SECRET=validation
export DOWNLOADER_WEBHOOK_SECRET=validation DATA_DIR=/test/data
compose_check() {
  local mode="$1"
  shift
  docker compose --env-file /dev/null --profile '*' "$@" config --no-env-resolution --format json |
    python3 -c 'import json, sys

mode = sys.argv[1]
services = json.load(sys.stdin)["services"]
bundled = {"coturn", "grafana", "prometheus"}.intersection(services)
if bundled:
    raise SystemExit(f"Unexpected infrastructure services: {sorted(bundled)}")
if any(svc.get("env_file") for svc in services.values()):
    raise SystemExit("Pass only named variables to individual services")
uses_socket = False
for name, svc in services.items():
    socket = any("docker.sock" in v["target"] or "docker.sock" in v.get("source", "")
                 for v in svc.get("volumes", []))
    if name == "lightrays":
        uses_socket = socket
    elif socket or svc.get("privileged") or svc.get("devices") or svc.get("gpus"):
        raise SystemExit(f"Unexpected container privileges on {name}")
runner = services["lightrays"]
env = runner["environment"]
assert not runner.get("profiles") and env["LIGHTRAYS_MEDIA_ENABLED"] == "1"
assert {"/cache", "/temp"} <= {v["target"] for v in runner["volumes"] if not v.get("read_only")}
assert uses_socket == (mode != "standard"), "Unexpected Docker access for Lightrays"
assert (env["LIGHTRAYS_GAME_CONTAINERS"] == "1") == (mode in ("dev", "gaming", "both"))
assert (env.get("LIGHTRAYS_MEDIA_RUNTIME") == "docker") == (mode in ("docker", "both"))
if mode != "dev":
    assert not runner.get("privileged")
    assert "/library" in {v["target"] for v in runner["volumes"] if v.get("read_only")}
    assert not runner.get("devices") and not runner.get("gpus"), "GPU grant must be optional"
    if mode in ("gaming", "both"):
        assert runner.get("network_mode") == "host" and not runner.get("ports")
    if len(services) > 1:
        for name in ("link-gateway", "torrent-downloader", "usenet-downloader"):
            assert not services[name].get("profiles"), f"{name} must be part of the default stack"
blocked = ("LIGHTRAYS_TURN_", "LIGHTRAYS_STUN_", "LIGHTRAYS_GOW_IMAGE", "LIGHTRAYS_MAX_SESSIONS",
           "LIGHTRAYS_SESSION_TIMEOUT_", "LIGHTRAYS_RECONNECT_", "LIGHTRAYS_TWITCH_", "LIGHTRAYS_WS_TICKET_")
if any(key.startswith(blocked) for key in env):
    raise SystemExit("Pass only deployment settings to Lightrays")
if not any(v["target"] == env["LIGHTRAYS_STATE_DIR"] and not v.get("read_only") for v in runner["volumes"]):
    raise SystemExit("Lightrays requires persistent writable state")' "$mode"
}
compose_check standard -f compose.yaml
compose_check dev -f compose.dev.yaml
dir=deployment/docker
for base in docker-compose.yml runner.yaml; do
  games=gaming.yaml
  if [[ "$base" == runner.yaml ]]; then games=runner-gaming.yaml; fi
  compose_check standard -f "$dir/$base"
  compose_check docker -f "$dir/$base" -f "$dir/transcoding.yaml"
  compose_check gaming -f "$dir/$base" -f "$dir/$games"
  compose_check both -f "$dir/$base" -f "$dir/$games" -f "$dir/transcoding.yaml"
done
