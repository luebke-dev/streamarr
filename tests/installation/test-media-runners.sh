#!/usr/bin/env bash
# Run only in the fresh, disposable Compose project from test-browser.cjs.
set -euo pipefail
umask 077

here=$(cd "$(dirname "$0")" && pwd)
credential=${1:?Provide the credential file created by the disposable browser test}
test -s "$credential"
primary=$(docker compose ps -q coordinator)
test -n "$primary"
# Transcodes and probes must work using isolated workers even though the runner
# itself no longer contains either media executable.
docker exec "$primary" sh -ec 'test ! -e /var/run/docker.sock && test -S /run/streamarr-runtime/control.sock && ! command -v ffmpeg && ! command -v ffprobe'
broker=$(docker compose ps -q coordinator-runtime)
docker exec "$broker" sh -ec 'test -S /var/run/docker.sock && test ! -e /keys && test ! -e /run/secrets/runner'
test "$(docker inspect "$broker" --format '{{.HostConfig.NetworkMode}}')" = none
network=$(docker inspect "$primary" --format '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}}{{end}}')
[[ $network =~ ^[a-zA-Z0-9._-]+$ && $network != host && $network != bridge ]]
library=$(docker inspect "$primary" --format '{{range .Mounts}}{{if eq .Destination "/library"}}{{.Source}}{{end}}{{end}}')
[[ $library == /*/library && -d $library/movies ]]

scratch=$(mktemp -d)
project=streamarr-fixture-$(openssl rand -hex 6)
recovery=$(openssl rand -hex 16)
cp "$here/../../deployment/docker/runner.yaml" "$scratch/"
mkdir -m 755 "$scratch/input" "$scratch/runner-state"
install -m 644 "$credential" "$scratch/input/password"
openssl rand -hex 32 >"$scratch/runner.key"
install -m 644 "$scratch/runner.key" "$scratch/input/secondary"
cat >"$scratch/net.yaml" <<'YAML'
services:
  coordinator:
    ports: !reset []
    restart: "no"
YAML

# Optional on an isolated machine. Expose one render device to the second
# runner only, without giving either Python service access to hardware.
if [[ -n ${TEST_RUNNER_DRM:-} ]]; then
  [[ $TEST_RUNNER_DRM =~ ^/dev/dri/renderD[0-9]+$ && -c $TEST_RUNNER_DRM ]]
  printf '    devices: &test-device\n      - "%s:%s:rw"\n' "$TEST_RUNNER_DRM" "$TEST_RUNNER_DRM" >> "$scratch/net.yaml"
fi

cat >>"$scratch/net.yaml" <<'YAML'
  coordinator-runtime:
    restart: "no"
    environment:
      COORDINATOR_INSTANCE: interrupted
YAML
if [[ -n ${TEST_RUNNER_DRM:-} ]]; then printf '    devices: *test-device\n' >> "$scratch/net.yaml"; fi

secondary() {
  DATA_DIR="${library%/library}" docker compose --project-name "$project" \
    -f "$scratch/runner.yaml" -f "$scratch/net.yaml" "$@"
}
owner="label=io.streamarr.coordinator.media-owner=$project:coordinator-runtime:interrupted"
cleanup() {
  secondary down --volumes >/dev/null 2>&1 || true
  # A failed test may have interrupted cleanup of a labelled fixture job.
  docker ps -aq --filter "$owner" | xargs -r docker rm -fv >/dev/null || true
  rm -r -- "$scratch"
}
trap cleanup EXIT
check() {
  docker compose run --rm --no-deps -T -v "$scratch/input:/fixture:ro,z" \
    -e CHECK_RECOVERY_ID="$recovery" -e CHECK_OFFLINE_RUNNER="$1" -e CHECK_GPU="${TEST_RUNNER_DRM:+1}" backend python - <"$here/test-media-runners.py"
}

secondary up -d --wait --wait-timeout 120 --pull never
# Compose assigns the service name "coordinator" as a DNS alias. Attach
# manually so the two hosts never share the primary runner's DNS name.
docker network connect --alias media-secondary "$network" "$(secondary ps -q coordinator)"
check 0
# Interrupt only the extra fixture. The primary service and shared storage
# stay online and the existing play token must remain valid.
test -n "$(docker ps -q --filter "$owner")"
secondary kill -s KILL coordinator
for _ in {1..50}; do
  [[ -n $(docker ps -q --filter "$owner") ]] || break
  sleep 0.1
done
test -z "$(docker ps -q --filter "$owner")" || { echo "Encoder survived its coordinator"; exit 1; }
secondary down --volumes
check 1
