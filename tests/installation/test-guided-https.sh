#!/usr/bin/env bash
# An isolated Caddy and nginx, no public listeners, live DNS or ACME calls.
set -euo pipefail
base=${1:?directory with generated guided-install fixtures}
[[ $base == /*/guided && -f $base/own.json && -f $base/auto.json ]] || exit 2
project="tls-check-$(openssl rand -hex 8)"
export COMPOSE_PROJECT_NAME=$project
unset COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_PROFILES
cd "$base"
mkdir socket
# The test directory itself is private. nginx runs as uid 1001.
chmod 0733 socket
python3 - <<'PY'
import os,json
from pathlib import Path
plan=json.loads(Path("own.json").read_text())
configs=plan["configs"]
auto=json.loads(Path("auto.json").read_text())["configs"]
for v in configs.values():
    v.pop("name",None)
configs["automatic"]={"content":auto["https-site"]["content"]}
configs["probe"]={"content":'''location = /test {
    return 200 "$$streamarr_scheme $$remote_addr $$http_x_streamarr_remote";
}'''}
def config(source,target):
    return {"source":source,"target":target}
services={}
for svc,var in (("frontend","TEST_FRONTEND_IMAGE"),("link-gateway","TEST_CADDY_IMAGE")):
    original=plan["services"][svc]
    services[svc]={"image":os.getenv(var) or original["image"],"network_mode":"none",
                   "configs":[config(c["source"],c["target"]) for c in original["configs"]],
                   "volumes":["./socket:/run/streamarr-proxy:" + ("ro,z" if svc=="link-gateway" else "rw,z")]}
front=services["frontend"]
front["configs"].append(config("probe","/etc/nginx/streamarr/probe.conf"))
front["environment"]={"NGINX_LOCAL_RESOLVERS":"127.0.0.11","NGINX_ENVSUBST_FILTER":"^NGINX_LOCAL_RESOLVERS$$"}
gw=services["link-gateway"]
gw["volumes"]+=["./cert.pem:/run/streamarr-cert.pem:ro,z","./key.pem:/run/streamarr-key.pem:ro,z"]
services["auto"]={**gw,"configs":[config("link-gateway","/etc/caddy/Caddyfile"),
                                  config("automatic","/etc/caddy/streamarr/https.caddy")],
                  "command":["caddy","validate","--config","/etc/caddy/Caddyfile"]}
Path("tls.json").write_text(json.dumps({"services":services,"configs":configs}))
PY
compose() { docker compose -f tls.json "$@"; }
cleanup() {
    if [[ $? != 0 ]]; then compose logs --tail=15 >&2; fi
    compose down --timeout 5 --volumes
}
trap cleanup EXIT
compose run --rm --no-deps auto
compose up -d link-gateway frontend
# All requests originate inside containers with no network except their loopback.
probe=$(compose exec -T link-gateway curl -fsS --noproxy '*' --cacert /run/streamarr-cert.pem \
    --resolve media.example.org:8443:127.0.0.1 --retry-all-errors --retry 5 --retry-delay 1 --max-time 4 \
    -H 'X-Streamarr-Remote: 1' https://media.example.org:8443/test)
[[ $probe == 'https 127.0.0.1 ' ]] || { printf 'Unexpected HTTPS response "%s"\n' "$probe"; exit 1; }
plain=$(compose exec -T frontend curl -fsS --noproxy '*' http://127.0.0.1:3000/test)
[[ $plain == 'http 127.0.0.1 ' ]] || exit 1
echo 'Both TLS configurations validated, Caddy to nginx and loopback verified'
