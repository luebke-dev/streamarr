#!/usr/bin/env bash
# Offline rendering checks only. These do not exercise a live Kubernetes deployment.
set -euo pipefail
cd "$(dirname "$0")/../.."
chart=deployment/helm/streamarr
args=(--namespace streamarr-test --set secrets.existingSecret=streamarr-test)
helm lint "$chart" "${args[@]}"

# Exercise the exact external database example from the advanced admin guide.
# shellcheck disable=SC2016 # Literal Markdown fences.
example=$(sed -n '/^```yaml title="my-values.yaml"$/,/^```$/p' docs/docs/administration/advanced/helm.md | sed '1d;$d')
test -n "$example"
rendered=$(helm template streamarr "$chart" --namespace streamarr -f - <<<"$example")
for expected in 'database.example.org' 'streamarr-database' 'name: streamarr-frontend' 'name: streamarr-backend-python' 'pre-install,pre-upgrade'; do
    grep -Fq "$expected" <<<"$rendered"
done
if grep -qE 'type: NodePort|kind: Ingress|name: streamarr-postgres$' <<<"$rendered"; then
    echo "The documented test configuration must use private services and external PostgreSQL." >&2
    exit 1
fi

for gaming in false true; do
  mode=pvc
  if [[ $gaming == true ]]; then mode=hostPath; fi
  manifest=$(helm template streamarr "$chart" "${args[@]}" \
    --set coordinator.gaming="$gaming" --set persistence.mode="$mode")
  grep -q 'name: COORDINATOR_K8S_POD_NAME' <<<"$manifest"
  grep -Fq 'proxy_set_header X-Streamarr-HEVC $http_x_streamarr_hevc;' <<<"$manifest"
  grep -q 'serviceAccountName: streamarr-coordinator' <<<"$manifest"
  grep -Fq 'resources: ["jobs"]' <<<"$manifest"
  grep -Fq 'policyTypes: [Ingress, Egress]' <<<"$manifest"
  grep -q 'path: /ready' <<<"$manifest"
  grep -Eq 'value: "ghcr.io/luebke-dev/streamarr-retro:sha-[a-f0-9]{40}@sha256:[a-f0-9]{64}"' <<<"$manifest"
  if grep -Fq '/var/run/docker.sock' <<<"$manifest"; then
    echo "Unexpected host daemon access in Helm" >&2
    exit 1
  fi
  if [[ $gaming == true ]]; then
    grep -q 'name: COORDINATOR_K8S_NODE_NAME' <<<"$manifest"
    for port in 55400 55401 55402 55403; do
      grep -Fq "protocol: UDP, port: $port }" <<<"$manifest"
    done
    if grep -Fq 'protocol: UDP, port: 55404' <<<"$manifest"; then
      echo "Unexpected fifth controller port" >&2
      exit 1
    fi
    grep -q 'name: streamarr-coordinator-session-runner' <<<"$manifest"
  elif grep -q 'session-runner' <<<"$manifest"; then
    echo "Unexpected game permissions in a media-only release" >&2
    exit 1
  fi
done
if helm template streamarr "$chart" "${args[@]}" --set coordinator.runtime=docker >/dev/null 2>&1; then
  echo "The chart must reject an unsupported container runtime" >&2
  exit 1
fi
