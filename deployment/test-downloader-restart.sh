#!/usr/bin/env bash
# Only run in the disposable installer project after the browser scan.
set -euo pipefail
export TORRENT_ENABLE_DHT=false
compose() { docker compose --profile usenet --profile torrent "$@"; }
state() {
    local service
    for service in torrent-downloader usenet-downloader; do
        compose exec -T "$service" sh -ec 'test -s "$DATABASE_PATH"; stat -c "%d:%i" "$DATABASE_PATH"'
    done
}
before=$(state)
compose up -d --no-deps --force-recreate torrent-downloader usenet-downloader
for service in torrent-downloader usenet-downloader; do
    address=$(compose port "$service" 3000)
    [[ $address == 127.0.0.1:* ]]
    curl -fsS --retry 20 --retry-delay 1 --retry-all-errors --max-time 5 "http://$address/api/health" |
        python3 -c 'import json,sys; assert json.load(sys.stdin)["status"]=="ok"'
done
after=$(state)
test "$before" = "$after"
echo 'Both downloaders reopened their original databases'
