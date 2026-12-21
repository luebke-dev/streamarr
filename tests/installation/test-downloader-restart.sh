#!/usr/bin/env bash
# Only run in the disposable installer project after the browser scan.
set -euo pipefail
compose() { docker compose "$@"; }
state() {
    local service
    for service in torrent-downloader usenet-downloader; do
        compose exec -T "$service" sh -ec 'test -s "$DATABASE_PATH"; stat -c "%d:%i" "$DATABASE_PATH"'
    done
}
before=$(state)
compose up -d --wait --wait-timeout 90 --no-deps --force-recreate torrent-downloader usenet-downloader
compose exec -T backend python - <<'PYTHON'
import json
from urllib.request import urlopen
for service in ("torrent-downloader", "usenet-downloader"):
    with urlopen(f"http://{service}:3000/api/health",timeout=5) as response:
        assert json.load(response)["status"] == "ok"
PYTHON
after=$(state)
test "$before" = "$after"
echo 'Both downloaders reopened their original databases'
