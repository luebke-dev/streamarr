"""Bounded admin history supplied by the existing metrics sampler leader."""

import asyncio
import json
import logging
import os
import re
import time
from collections import Counter
from pathlib import Path

import httpx
from sqlalchemy import select

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.http.http import get_pinned_async_client
from streamarr.modules.computing.services import runners
from streamarr.modules.indexers.models.indexer import Indexer

logger = logging.getLogger(__name__)
_HISTORY = "admin:metrics:history:v1"
_LAST = "admin:metrics:last:v1"
_INDEXER = "admin:indexer:health:"


async def record_indexer(indexer, ok):
    """Reuse real search and RSS outcomes. No synthetic queries or credentials."""
    if not getattr(indexer, "guid", None):
        return
    try:
        async with asyncio.timeout(0.25):
            redis = await get_redis()
            await redis.set(
                _INDEXER + str(indexer.guid),
                json.dumps([ok, int(time.time())]),
                ex=86400,
            )
    except Exception:
        logger.debug("Index health unavailable", exc_info=True)


async def indexer_health(db):
    rows = (
        await db.execute(
            select(Indexer.guid, Indexer.label)
            .where(Indexer.enabled.is_(True))
            .order_by(Indexer.label)
        )
    ).all()
    if not rows:
        return []
    redis = await get_redis()
    results = await redis.mget([_INDEXER + str(row.guid) for row in rows])
    return [
        {"name": row.label, "ok": ok, "at": at}
        for row, result in zip(rows, results, strict=True)
        for ok, at in [json.loads(result) if result else (None, None)]
    ]


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def local_sample(root=Path("/")):
    """Linux host counters except network, which belongs to the API namespace."""
    proc = root / "proc"
    sample = {"at": time.time(), "gpus": []}
    stat = _read(proc / "stat").splitlines()
    if stat and stat[0].startswith("cpu "):
        ticks = [int(x) for x in stat[0].split()[1:9]]
        if len(ticks) >= 5:
            sample["ticks"] = sum(ticks)
            sample["idle"] = ticks[3] + ticks[4]
    mem = {}
    for line in _read(proc / "meminfo").splitlines():
        key, _, value = line.partition(":")
        if key in {"MemTotal", "MemAvailable"}:
            mem[key] = int(value.split()[0]) * 1024
    if len(mem) == 2:
        sample["ram_total"] = mem["MemTotal"]
        sample["ram_used"] = mem["MemTotal"] - mem["MemAvailable"]
    for line in _read(proc / "net/dev").splitlines():
        name, _, rest = line.partition(":")
        fields = rest.split()
        if name.strip() != "lo" and len(fields) >= 9:
            for field, value in (("rx", fields[0]), ("tx", fields[8])):
                sample[field] = sample.get(field, 0) + int(value)
    return sample


def _counter(value, limit=2**64 - 1):
    return value if type(value) is int and 0 <= value <= limit else None


def _devices(rows):
    """Keep only public readings and the opaque inventory ID, never device paths."""
    devices = []
    for row in rows[:128]:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        if not isinstance(name, str) or not name.strip() or not name.isprintable():
            continue
        device = {
            "name": name[:180],
            "busy": _counter(row.get("busy"), 100),
            "used": _counter(row.get("used")),
            "total": _counter(row.get("total")),
        }
        ident = row.get("id")
        if isinstance(ident, str) and re.fullmatch(r"[a-f0-9]{16}", ident):
            device["id"] = ident
        devices.append(device)
    return devices


async def _runner_sample(host):
    point = {
        "id": host.id,
        "name": host.policy.name or "Coordinator",
        "status": "unavailable",
        "gpus": [],
    }
    try:
        async with asyncio.timeout(2.5):
            client = await get_pinned_async_client(host.url, runner=True)
            response = await client.get(
                host.url + "/api/gpu-samples",
                params={"system": "true"},
                headers=host.headers("system-monitor", "coordinator:metrics"),
                timeout=2,
                follow_redirects=False,
            )
            response.raise_for_status()
            payload = response.json()
        # Runners predating host counters ignore the query and return the GPU array.
        if isinstance(payload, list):
            return {**point, "status": "gpu_only", "gpus": _devices(payload)}
        if not isinstance(payload, dict) or not isinstance(payload.get("gpus"), list):
            return point
        point["gpus"] = _devices(payload["gpus"])
        hostname = payload.get("hostname")
        if (
            not host.policy.name
            and isinstance(hostname, str)
            and hostname.isprintable()
        ):
            point["name"] = hostname.strip()[:80] or point["name"]
        counts = payload.get("counters")
        if not isinstance(counts, dict):
            point["status"] = "gpu_only"
            return point
        point["status"] = "ok"
        for field in ("ticks", "idle", "ram_total", "ram_used", "rx", "tx"):
            if (value := _counter(counts.get(field))) is not None:
                point[field] = value
        instance = counts.get("instance")
        if isinstance(instance, str) and re.fullmatch(r"[a-f0-9-]{36}", instance):
            point["node"] = instance
        return point
    except (TimeoutError, httpx.HTTPError, ValueError, TypeError, runners.Unavailable):
        return point


async def _runner_samples():
    """Sample all registered hosts, including draining hosts, once per interval."""
    nodes = await runners.hosts()
    samples = await asyncio.gather(*(_runner_sample(host) for host in nodes))
    names = Counter(host["name"] for host in samples)
    for host in samples:
        if names[host["name"]] > 1:
            host["name"] += f" · {host['id'][:8]}"
    return samples


async def label_playback_hosts(rows):
    """Direct players may have no known runner. Never assume the default host."""
    if not any(row.get("runner_id") for row in rows):
        return
    latest = await latest_point()
    labels = {h["id"]: h["name"] for h in (latest or {}).get("hosts", [])}
    for row in rows:
        if name := labels.get(row.get("runner_id")):
            row["runner_name"] = name


def rates(sample, previous):
    elapsed = sample["at"] - previous.get("at", sample["at"])
    if elapsed <= 0:
        return
    if sample.get("node") != previous.get("node"):
        return
    ticks = sample.get("ticks", 0) - previous.get("ticks", 0)
    if ticks > 0 and "ticks" in previous and "idle" in previous and "idle" in sample:
        idle = sample["idle"] - previous["idle"]
        if 0 <= idle <= ticks:
            sample["cpu"] = round(100 * (1 - idle / ticks), 1)
    for field in ("rx", "tx"):
        if field in sample and field in previous and sample[field] >= previous[field]:
            sample[field + "_bps"] = round((sample[field] - previous[field]) / elapsed)


def _update_rates(point, previous, interval):
    """Keep raw counters only in the private, short-lived baseline."""
    if point.get("node") and point["at"] - previous.get("at", 0) <= interval * 3:
        rates(point, previous)
    baseline = {"at": point["at"]}
    for key in ("ticks", "idle", "rx", "tx", "node"):
        if key in point:
            baseline[key] = point.pop(key)
    return baseline


async def sample_resources(redis, storage, downloaders, interval):
    point, hosts = await asyncio.gather(
        asyncio.to_thread(local_sample), _runner_samples()
    )
    point["node"] = os.uname().nodename
    last = json.loads(await redis.get(_LAST) or "{}")
    latest = _update_rates(point, last, interval)
    latest["hosts"] = {}
    for host in hosts:
        host["at"] = point["at"]
        previous = last.get("hosts", {}).get(host["id"], {})
        latest["hosts"][host["id"]] = _update_rates(host, previous, interval)
        del host["at"]
    point["hosts"] = hosts
    point["storage"] = storage
    async with redis.pipeline() as pipe:
        pipe.set(_LAST, json.dumps(latest), ex=int(interval * 4))
        pipe.lpush(_HISTORY, json.dumps(point))
        pipe.ltrim(_HISTORY, 0, 119)
        pipe.expire(_HISTORY, max(7200, int(interval * 120)))
        pipe.set(_HISTORY + ":clients", json.dumps(downloaders), ex=int(interval * 4))
        await pipe.execute()


async def _worker():
    url = os.getenv("STREAMARR_WORKER_METRICS_URL", "http://worker:9100/metrics")
    async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
        response = await client.get(url)
        return response.is_success and any(
            line.startswith("streamarr_worker_up ") and float(line.split()[1]) == 1
            for line in response.text.splitlines()
        )


async def probe(check):
    try:
        async with asyncio.timeout(3):
            return await check()
    except Exception:
        return False


async def latest_point():
    """Read one cached measurement. Opening a dashboard never polls a runner."""
    try:
        async with asyncio.timeout(0.5):
            redis = await get_redis()
            raw = await redis.lindex(_HISTORY, 0)
        return json.loads(raw) if raw else None
    except Exception:
        logger.debug("Latest admin metrics unavailable", exc_info=True)
        return None


async def monitor_snapshot(db, interval, *, latest=False):
    if latest:
        point = await latest_point()
        return {
            "at": time.time(),
            "interval": interval,
            "history": [point] if point else [],
        }
    from streamarr.infrastructure.observability import readiness

    checks = {
        "database": readiness.check_database,
        "redis": readiness.check_redis,
        "elasticsearch": readiness.check_elasticsearch,
        "worker": _worker,
    }
    status = dict(
        zip(
            checks,
            await asyncio.gather(*(probe(c) for c in checks.values())),
            strict=True,
        )
    )
    status["api"] = True
    history = []
    downloaders = None
    indexers = None
    if status["redis"]:
        try:
            async with asyncio.timeout(3):
                redis = await get_redis()
                data = await redis.lrange(_HISTORY, 0, 119)
                history = [json.loads(point) for point in reversed(data)]
                downloaders = json.loads(
                    await redis.get(_HISTORY + ":clients") or "null"
                )
                if status["database"]:
                    indexers = await indexer_health(db)
        except Exception:
            logger.warning("Admin metrics partially unavailable", exc_info=True)
    sample = history[-1] if history else {}
    hosts = sample.get("hosts")
    status["coordinator"] = (
        all(host["status"] != "unavailable" for host in hosts)
        if hosts and 0 <= time.time() - sample["at"] <= 3 * interval
        else None
    )
    return {
        "at": time.time(),
        "interval": interval,
        "history": history,
        "checks": status,
        "downloaders": downloaders,
        "indexers": indexers,
    }
