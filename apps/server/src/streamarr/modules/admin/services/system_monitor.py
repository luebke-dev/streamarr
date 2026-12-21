"""Bounded admin history supplied by the existing metrics sampler leader."""

import asyncio
import json
import logging
import os
import time
from pathlib import Path

import httpx
from sqlalchemy import select

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.computing.services import runners
from streamarr.modules.indexers.models.indexer import Indexer
from streamarr.modules.setup.services.setup_graphics import gaming_ready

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


async def _gpu_samples():
    """Only show devices a registered runner can actually use."""

    async def read(host):
        try:
            async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
                response = await client.get(
                    host.url + "/api/gpu-samples",
                    headers=host.headers("system-monitor", "lightrays:metrics"),
                )
                response.raise_for_status()
                devices = response.json()
                name = host.policy.name or host.id[:8]
                return [
                    {
                        "name": f"{name} · {row['name']}"
                        if len(nodes) > 1
                        else row["name"],
                        **{
                            k: row[k] if type(row.get(k)) is int else None
                            for k in ("busy", "used", "total")
                        },
                    }
                    for row in devices[:128]
                    if isinstance(row, dict) and isinstance(row.get("name"), str)
                ]
        except (httpx.HTTPError, ValueError, TypeError, runners.Unavailable):
            return []

    nodes = await runners.hosts()
    samples = await asyncio.gather(*(read(n) for n in nodes))
    return [gpu for sample in samples for gpu in sample]


def rates(sample, previous):
    elapsed = sample["at"] - previous.get("at", sample["at"])
    if elapsed <= 0:
        return
    if sample.get("node") != previous.get("node"):
        return
    ticks = sample.get("ticks", 0) - previous.get("ticks", 0)
    if ticks > 0 and "idle" in previous and "idle" in sample:
        idle = sample["idle"] - previous["idle"]
        if 0 <= idle <= ticks:
            sample["cpu"] = round(100 * (1 - idle / ticks), 1)
    for field in ("rx", "tx"):
        if field in sample and field in previous and sample[field] >= previous[field]:
            sample[field + "_bps"] = round((sample[field] - previous[field]) / elapsed)


async def sample_resources(redis, storage, downloaders, interval):
    point, devices = await asyncio.gather(
        asyncio.to_thread(local_sample), _gpu_samples()
    )
    point["gpus"].extend(devices)
    point["node"] = os.uname().nodename
    last = await redis.get(_LAST)
    if last:
        rates(point, json.loads(last))
    latest = json.dumps(
        {k: point.pop(k) for k in ("ticks", "idle", "rx", "tx", "node") if k in point}
        | {"at": point["at"]}
    )
    point["storage"] = storage
    async with redis.pipeline() as pipe:
        pipe.set(_LAST, latest, ex=int(interval * 4))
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


async def monitor_snapshot(db, interval):
    from streamarr.infrastructure.observability import readiness

    checks = {
        "database": readiness.check_database,
        "redis": readiness.check_redis,
        "elasticsearch": readiness.check_elasticsearch,
        "worker": _worker,
        "lightrays": gaming_ready,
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
    return {
        "at": time.time(),
        "interval": interval,
        "history": history,
        "checks": status,
        "downloaders": downloaders,
        "indexers": indexers,
    }


async def playback_resources():
    """Only expose recent host counters, without probing devices on every poll."""
    from streamarr.infrastructure.observability.sampler import _sampler_interval

    try:
        async with asyncio.timeout(0.3):
            redis = await get_redis()
            point = json.loads(await redis.lindex(_HISTORY, 0) or "null")
        if point and 0 <= time.time() - point["at"] <= 3 * _sampler_interval():
            return {
                "at": point["at"],
                "tx_bps": point.get("tx_bps"),
                "gpus": [
                    {"name": gpu["name"], "busy": gpu["busy"]}
                    for gpu in point.get("gpus", [])
                    if gpu.get("busy") is not None
                ],
            }
    except Exception:
        logger.debug("Playback counters unavailable", exc_info=True)
    return None
