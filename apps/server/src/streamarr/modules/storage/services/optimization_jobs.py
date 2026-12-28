"""Advance one background Coordinator job without holding locks during the encode."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.computing.services.computing import ComputingService
from streamarr.modules.computing.services.job_client import collect_jobs, job_request
from streamarr.modules.computing.services.runners import Unavailable as HostUnavailable
from streamarr.modules.libraries.services.library_scanner import LibraryScanBusy
from streamarr.modules.libraries.types.base import structure_probe_data
from streamarr.modules.media.models.media import MediaFile
from streamarr.modules.storage.services import optimization_archive as archive
from streamarr.modules.storage.services import optimization_files as files
from streamarr.modules.storage.services import optimization_plan as plans
from streamarr.modules.storage.services.favorite_retention import read_optimization
from streamarr.modules.storage.services.retention_files import (
    inspect_source,
    matches_registration,
    remove_source,
)
from streamarr.modules.transcoding.formats import TranscodingDisallowedError


async def defer(db: AsyncSession, file: MediaFile, minutes: int, reason: str) -> str:
    file.optimization = {"state": "waiting", "reason": reason}
    file.optimization_due_at = datetime.now(UTC) + timedelta(minutes=minutes)
    await db.commit()
    return reason


def _session(info: dict) -> str:
    return "opt-" + UUID(info["token"]).hex


async def start(db: AsyncSession, file: MediaFile, info: dict) -> str:
    """Persist the unique output name even if the request times out after dispatch."""
    file, policy = await archive.lock_source(
        db, file.media_item_guid, file.file_path, info
    )
    if (
        not await archive.wanted(db, file, policy, info)
        or not matches_registration(file, info["identity"])
        or await asyncio.to_thread(inspect_source, Path(file.file_path))
        != info["identity"]
    ):
        raise archive.Unavailable("Source or policy changed")
    info = {
        **info,
        "state": "running",
        "token": uuid4().hex,
        "started_at": datetime.now(UTC).isoformat(),
    }
    info.pop("task", None)
    file.optimization = info
    file.optimization_due_at = None
    await db.commit()
    try:
        job = await ComputingService(db).start_optimization(
            file.file_path,
            _session(info),
            info["spec"],
            plans.dimensions(info["probe"]),
        )
    except TranscodingDisallowedError:
        # A forbidden encoder must not prevent a requested lossless track edit.
        if remux := plans.remux_only(info["spec"]):
            return await start(db, file, {**info, "spec": remux})
        return await defer(db, file, 60, "codec_unavailable")
    except HostUnavailable:
        return await defer(db, file, 10, "unavailable")
    file.optimization = {**info, "task": job}
    await db.commit()
    return "running"


async def _lookup(db: AsyncSession, info: dict) -> dict | None:
    if task := info.get("task"):
        try:
            job = await job_request(task, db=db)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None
            raise
        if job.get("labels", {}).get("optimization.session_id") != _session(info):
            raise archive.Unavailable("Unexpected job")
        return {**job, "task_id": task}
    jobs, offline = await collect_jobs(db)
    for job in jobs:
        if job.get("labels", {}).get("optimization.session_id") == _session(info):
            return job
    if offline:
        raise HostUnavailable("Host unavailable")
    return None


async def _fallback(db: AsyncSession, file: MediaFile, info: dict) -> str:
    """A low video saving must never suppress an independently requested remux."""
    remux = plans.remux_only(info["spec"])
    if remux:
        return await start(db, file, {**info, "spec": remux})
    return await defer(db, file, 30 * 24 * 60, "low_savings")


async def _stage(db: AsyncSession, file: MediaFile, info: dict) -> str:
    task = info["spec"]
    result = files.output(info["token"], task["container"])
    report = await asyncio.to_thread(files.report, result)
    if report.get("skipped") == "low_savings":
        return await _fallback(db, file, info)
    encoded = await asyncio.to_thread(inspect_source, result)
    if not encoded:
        raise ValueError("Missing optimization output")
    original_size = info["identity"]["file_size"]
    output_size = encoded["file_size"]
    if not plans.enough_space_saved(task, original_size, output_size):
        return await _fallback(db, file, info)
    plans.verify(info["probe"], report, task, original_size, output_size)
    report["format"]["filename"] = file.file_path
    token = UUID(info["token"])
    path = Path(file.file_path)
    # Large copies happen outside the short database swap transaction.
    await db.commit()
    staged = await asyncio.to_thread(
        files.stage, result, path, token, info["identity"], encoded
    )
    try:
        await archive.prepare(db, file, info, staged, structure_probe_data(report))
    except (LibraryScanBusy, ValueError):
        await asyncio.to_thread(remove_source, files.archive_path(path, token), staged)
        raise
    await archive.resume(db, token)
    return "optimized"


async def poll(db: AsyncSession, file: MediaFile) -> str:
    info = file.optimization or {}
    job = await _lookup(db, info)
    age = datetime.now(UTC) - datetime.fromisoformat(info["started_at"])
    if not job and age < timedelta(minutes=3):
        return "pending"
    policy = await read_optimization(db, info["category"])
    keep = await archive.wanted(db, file, policy, info)
    if job and job["status"] in {"running", "pending"}:
        if not keep or age > timedelta(days=1):
            await ComputingService(db).terminate_task(job["task_id"])
        return "running"
    try:
        if not job or job["status"] != "completed" or not keep:
            return await defer(db, file, 15, "interrupted")
        return await _stage(db, file, info)
    finally:
        await asyncio.to_thread(
            files.discard_result, info["token"], info["spec"]["container"]
        )
