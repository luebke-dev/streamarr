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
engine = services["lightrays-runtime"]
runner = services["lightrays"]
assert engine["image"] == runner["image"]
assert engine["network_mode"] == "none" and engine["read_only"]
assert not engine.get("ports") and not engine.get("secrets")
assert "LIGHTRAYS_JWT_SECRET" not in engine["environment"]
control = {}
for name, svc in services.items():
    volumes = svc.get("volumes", [])
    socket = any("docker.sock" in v["target"] or "docker.sock" in v.get("source", "") for v in volumes)
    if socket != (name == "lightrays-runtime") or svc.get("privileged") or svc.get("devices") or svc.get("gpus"):
        raise SystemExit(f"Unexpected container privileges on {name}")
    for v in volumes:
        if v.get("source") == "runtime-control" or v["target"] == "/run/streamarr-runtime":
            assert v.get("source") == "runtime-control" and v["target"] == "/run/streamarr-runtime"
            assert name not in control and v["type"] == "volume"
            control[name] = v.get("read_only", False)
assert control == {"lightrays": True, "lightrays-runtime": False}
assert runner["cap_drop"] == engine["cap_drop"] == ["ALL"]
assert not {"/keys", "/run/secrets", "/state/lightrays"}.intersection(v["target"] for v in engine["volumes"])
env = runner["environment"]
assert not runner.get("profiles") and env["LIGHTRAYS_MEDIA_ENABLED"] == "1"
assert {"/cache", "/temp"} <= {v["target"] for v in runner["volumes"] if not v.get("read_only")}
assert engine["environment"]["LIGHTRAYS_GAME_CONTAINERS"] == env["LIGHTRAYS_GAME_CONTAINERS"]
assert {"CHOWN", "DAC_OVERRIDE"} <= set(runner["cap_add"])
if mode == "standard":
    assert not engine.get("cap_add")
assert env.get("LIGHTRAYS_RUNTIME", "docker") == "docker"
assert (env["LIGHTRAYS_GAME_CONTAINERS"] == "1") == (mode in ("dev", "gaming"))
if mode != "dev":
    assert not runner.get("privileged")
    assert "/library" in {v["target"] for v in runner["volumes"] if v.get("read_only")}
    assert not runner.get("devices") and not runner.get("gpus"), "GPU grant must be optional"
    if mode == "gaming":
        assert runner.get("network_mode") == "host" and not runner.get("ports")
    if "backend" in services:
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
  compose_check gaming -f "$dir/$base" -f "$dir/$games"
done
