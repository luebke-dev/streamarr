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
compose exec -T backend /app/.venv/bin/python - <<'PYTHON'
import asyncio
import os
from pathlib import Path

import httpx

os.environ["DOWNLOADER_WEBHOOK_SECRET"] = Path("/keys/DOWNLOADER_WEBHOOK_SECRET").read_text()
os.environ["SECRET_KEY"] = Path("/keys/SECRET_KEY").read_text()
from streamarr.modules.downloads.service_auth import DownloaderAuth


async def check():
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        for service in ("torrent", "usenet"):
            base = f"http://{service}-downloader:3000/api"
            assert (await client.get(f"{base}/health")).json()["status"] == "ok"
            assert (await client.get(f"{base}/jobs")).status_code == 401
            jobs = await client.get(f"{base}/jobs", auth=DownloaderAuth(service))
            assert jobs.status_code == 200 and isinstance(jobs.json(), list)


asyncio.run(check())
PYTHON
after=$(state)
test "$before" = "$after"
echo 'Both downloaders reopened their original databases'
