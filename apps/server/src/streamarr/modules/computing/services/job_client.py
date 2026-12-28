"""Address Coordinator jobs and obtain a bounded snapshot of each host."""

from __future__ import annotations

import asyncio
import re

import httpx

from streamarr.modules.computing.services import runners

_JOB = re.compile(r"coordinator:(default|[a-f0-9]{32}):([a-f0-9]{32})")


def remote_id(host: runners.Host, job: dict) -> str:
    value = f"coordinator:{host.id}:{job['task_id']}"
    if not _JOB.fullmatch(value):
        raise ValueError("Invalid Coordinator job ID")
    return value


async def job_request(task_id: str, method="GET", db=None) -> dict:
    match = _JOB.fullmatch(task_id)
    if not match:
        raise runners.Unavailable("Unknown or legacy job")
    host = await runners.by_id(match[1], db)
    result = await host.request(method, "jobs/" + match[2], timeout_seconds=8)
    return {} if result.status_code == 204 else result.json()


async def collect_jobs(
    db=None, *, owners: set[str] | None = None
) -> tuple[list[dict], set[str]]:
    """One bounded management request per host, also during draining."""

    async def fetch(host):
        try:
            response = await host.request("GET", "jobs", timeout_seconds=2)
            return [
                dict(j, task_id=remote_id(host, j), host=host.id)
                for j in response.json()
            ]
        except httpx.TransportError:
            host.mark_offline()
            return None
        except (httpx.HTTPError, ValueError, TypeError, KeyError, runners.Unavailable):
            return None

    hosts = [h for h in await runners.hosts(db) if owners is None or h.id in owners]
    snapshots = await asyncio.gather(*(fetch(h) for h in hosts))
    unavailable = {h.id for h, s in zip(hosts, snapshots, strict=True) if s is None}
    jobs = [j for snapshot in snapshots if snapshot for j in snapshot]
    jobs.sort(key=lambda j: j["status"] not in ("running", "pending"))
    return jobs, unavailable
