#!/usr/bin/env bash
# Render both supported storage modes offline. No cluster credentials required.
set -euo pipefail
cd "$(dirname "$0")/../.."
chart=deployment/helm/streamarr
args=(--namespace streamarr-test --set secrets.existingSecret=streamarr-test)
helm lint "$chart" "${args[@]}"
for gaming in false true; do
  mode=pvc
  if [[ $gaming == true ]]; then mode=hostPath; fi
  manifest=$(helm template streamarr "$chart" "${args[@]}" \
    --set lightrays.gaming="$gaming" --set persistence.mode="$mode")
  grep -q 'name: LIGHTRAYS_K8S_POD_NAME' <<<"$manifest"
  grep -q 'serviceAccountName: streamarr-lightrays' <<<"$manifest"
  grep -Fq 'resources: ["jobs"]' <<<"$manifest"
  grep -Fq 'policyTypes: [Ingress, Egress]' <<<"$manifest"
  grep -q 'path: /ready' <<<"$manifest"
  if grep -Fq '/var/run/docker.sock' <<<"$manifest"; then
    echo "Unexpected host daemon access in Helm" >&2
    exit 1
  fi
  if [[ $gaming == true ]]; then
    grep -q 'name: LIGHTRAYS_K8S_NODE_NAME' <<<"$manifest"
    grep -q 'protocol: UDP, port: 55400' <<<"$manifest"
    grep -q 'name: streamarr-lightrays-session-runner' <<<"$manifest"
  elif grep -q 'session-runner' <<<"$manifest"; then
    echo "Unexpected game permissions in a media-only release" >&2
    exit 1
  fi
done
if helm template streamarr "$chart" "${args[@]}" --set lightrays.runtime=docker >/dev/null 2>&1; then
  echo "The chart must reject an unsupported container runtime" >&2
  exit 1
fi
