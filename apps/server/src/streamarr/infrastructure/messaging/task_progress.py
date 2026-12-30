"""Small expiring snapshots of runs executing in Taskiq, keyed by middleware run id."""

import asyncio
import logging
import time
from contextvars import ContextVar

from streamarr.infrastructure.cache.redis_client import get_redis

logger = logging.getLogger(__name__)
_LIVE = "admin:tasks:live"
_TTL = 90
_current: ContextVar[dict | None] = ContextVar("current_run", default=None)
_CANCELLABLE = {
    "scan_media_libraries",
    "reindex_all",
    "reindex_movies",
    "reindex_shows",
    "reindex_games",
    "reindex_music",
    "reindex_books",
}


def _key(run_id):
    return f"admin:task:{run_id}"


async def _write(run):
    try:
        async with asyncio.timeout(1):
            redis = await get_redis()
            key = _key(run["run_id"])
            async with redis.pipeline() as pipe:
                pipe.hset(
                    key, mapping={k: v for k, v in run.items() if not k.startswith("_")}
                )
                pipe.expire(key, _TTL)
                pipe.zremrangebyscore(_LIVE, "-inf", time.time() - _TTL)
                pipe.zadd(_LIVE, {run["run_id"]: time.time()})
                pipe.expire(_LIVE, _TTL * 2)
                pipe.hget(key, "stop")
                return bool((await pipe.execute())[-1])
    except Exception:
        logger.debug("Task progress temporarily unavailable", exc_info=True)
        return False


async def _renew(run, owner):
    while not owner.done():
        await asyncio.sleep(_TTL // 3)
        if not owner.done():
            await _write(run)


async def start_run(run_id, task_id, category):
    run = {
        "run_id": run_id,
        "task_id": task_id,
        "category": category,
        "started": time.time(),
    }
    _current.set(run)
    await _write(run)
    run["_heartbeat"] = asyncio.create_task(_renew(run, asyncio.current_task()))


async def checkpoint(done: int, total: int | None = None) -> bool:
    """Only stop between complete work units. No forced task cancellation or retries."""
    run = _current.get()
    if not run:
        return False
    run["done"] = done
    if total is not None:
        run["total"] = total
    if await _write(run):
        run["_cancelled"] = True
        return True
    return False


async def finish_run(run_id):
    run = _current.get()
    if not run or run["run_id"] != run_id:
        return {}
    _current.set(None)
    heartbeat = run["_heartbeat"]
    heartbeat.cancel()
    await asyncio.gather(heartbeat, return_exceptions=True)
    try:
        async with asyncio.timeout(1):
            redis = await get_redis()
            async with redis.pipeline() as pipe:
                pipe.delete(_key(run_id))
                pipe.zrem(_LIVE, run_id)
                await pipe.execute()
    except Exception:
        logger.debug("Task snapshot will expire", exc_info=True)
    return {
        "duration_seconds": max(0, time.time() - run["started"]),
        "cancelled": bool(run.get("_cancelled")),
    }


async def list_runs():
    redis = await get_redis()
    now = time.time()
    ids = await redis.zrangebyscore(_LIVE, now - _TTL, "+inf")
    if not ids:
        return []
    async with redis.pipeline(transaction=False) as pipe:
        for rid in ids:
            pipe.hgetall(_key(rid))
        rows = await pipe.execute()
    return sorted(
        [
            {
                "run_id": row["run_id"],
                "task_id": row["task_id"],
                "category": row["category"],
                "elapsed": max(0, int(now - float(row["started"]))),
                "done": int(row["done"]) if "done" in row else None,
                "total": int(row["total"]) if "total" in row else None,
                "cancellable": row["task_id"] in _CANCELLABLE,
                "stopping": bool(row.get("stop")),
            }
            for row in rows
            if row.get("started")
        ],
        key=lambda r: -r["elapsed"],
    )


async def request_stop(run_id, actor):
    redis = await get_redis()
    key = _key(run_id)
    task = await redis.hget(key, "task_id")
    if task not in _CANCELLABLE:
        return False
    # Compare and set atomically so a completed run can never be recreated.
    return bool(
        await redis.eval(
            "if redis.call('hget',KEYS[1],'task_id') == ARGV[1] then redis.call('hset',KEYS[1],'stop',ARGV[2]); return 1 end return 0",
            1,
            key,
            task,
            str(actor),
        )
    )
