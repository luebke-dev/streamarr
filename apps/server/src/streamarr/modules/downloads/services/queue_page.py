"""Page the administration queue after overlaying the current transfer states."""

import asyncio
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import (
    BigInteger,
    Float,
    String,
    Uuid,
    bindparam,
    case,
    cast,
    column,
    func,
    or_,
    select,
    true,
    values,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, load_only
from sqlalchemy.sql.elements import ColumnClause

from streamarr.modules.downloads.album_scope import album_offer_clause
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.queries import SUPPORTED_DOWNLOAD, SUPPORTED_DOWNLOADER
from streamarr.modules.downloads.services.download_queue import read_downloads
from streamarr.modules.downloads.services.queue_results import (
    CHECKABLE,
    transfer_outcomes,
)
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.media.services.media_hierarchy import episode_clause
from streamarr.modules.users.models.user import User

_GROUPS = {
    "active": (
        "downloading",
        "in_progress",
        "importing",
        "preparing",
        "searching",
        "retrying_release",
    ),
    "queued": ("queued", "pending"),
    "paused": ("paused",),
    "completed": ("completed", "imported"),
    "failed": ("failed", "cancelled"),
}


class QueueQuery(BaseModel):
    user_guid: UUID | None = None
    page: int = Field(default=1, ge=1, le=1_000_000)
    per_page: int = Field(default=24, ge=1, le=100)
    group: Literal["all", "active", "queued", "paused", "completed", "failed"] = "all"
    search: str = Field(default="", max_length=256)
    order_by: Literal[
        "rank",
        "label",
        "status",
        "progress",
        "created_at",
        "speed_bps",
        "total_bytes",
        "downloader_name",
    ] = "rank"
    order_desc: bool = False
    known_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


@dataclass
class QueueState:
    live: dict[UUID, dict] = field(default_factory=dict)
    outcomes: dict[UUID, str] = field(default_factory=dict)

    def snapshot(self, db: AsyncSession):
        """Join one typed set instead of expanding a CASE branch for every job."""
        fields: tuple[ColumnClause, ...] = (
            column("guid", Uuid),
            column("state", String),
            column("progress", Float),
            column("speed_bps", BigInteger),
            column("total_bytes", BigInteger),
        )
        rows = [
            (
                guid,
                job["status"],
                job["progress"],
                job["speed_bps"],
                job["total_bytes"] or None,
            )
            for guid, job in self.live.items()
        ]
        for guid, outcome in self.outcomes.items():
            status = "failed" if outcome == "missing_segments" else outcome
            rows.append((guid, status, 100 if status == "completed" else 0, 0, None))
        if not rows:
            return None
        if db.get_bind().dialect.name == "postgresql":
            # A fixed number of bind parameters even for thousands of live jobs.
            arrays = [
                bindparam(None, list(items), type_=ARRAY(col.type))
                for col, items in zip(fields, zip(*rows, strict=True), strict=True)
            ]
            return func.unnest(*arrays).table_valued(*fields).render_derived()
        return values(*fields).data(rows).cte("snapshot")


def _queue_group(snapshot):
    saved = func.lower(Download.status)
    current = func.coalesce(snapshot.c.state, saved) if snapshot is not None else saved
    # Never let a late snapshot override a concurrent import or failure.
    return case(
        (saved.in_(_GROUPS["completed"]), "completed"),
        (saved.in_(_GROUPS["failed"]), "failed"),
        (~SUPPORTED_DOWNLOAD, "other"),
        *((current.in_(states), group) for group, states in _GROUPS.items()),
        else_="other",
    )


def _with_snapshot(query, snapshot):
    if snapshot is None:
        return query
    return query.outerjoin(
        snapshot,
        (Download.guid == snapshot.c.guid)
        & func.lower(Download.status).in_((*CHECKABLE, "pending")),
    )


def _scope(params: QueueQuery):
    return Download.user_guid == params.user_guid if params.user_guid else true()


async def _queue_state(
    db: AsyncSession, jobs: list[dict], params: QueueQuery
) -> QueueState:
    # Only open transfers need reconciliation. Keep large release metadata,
    # receipts and joined media details out of the scan.
    state = QueueState()
    live = {(job["downloader_guid"], job["id"]): job for job in jobs}
    names: dict[tuple[UUID, str], dict | None] = {}
    for entry in jobs:
        # Without an external ID only a unique title can identify a live job.
        key = entry["downloader_guid"], entry["name"]
        if not params.user_guid and entry["name"]:
            names[key] = None if key in names else entry
    pending: dict[Downloader, dict[str, list[UUID]]] = defaultdict(dict)
    rows = await db.execute(
        select(
            Download.guid,
            Download.external_id,
            Download.title,
            Download.status,
            Downloader,
        )
        .join(Downloader, Download.downloader_id == Downloader.guid)
        .options(load_only(Downloader.type, Downloader.host, Downloader.verify_ssl))
        .where(
            _scope(params),
            SUPPORTED_DOWNLOADER,
            func.lower(Download.status).in_((*CHECKABLE, "pending")),
        )
    )
    for guid, job_id, title, status, downloader in rows:
        job = (
            live.get((downloader.guid, job_id))
            if job_id
            else names.get((downloader.guid, title))
        )
        if job:
            state.live[guid] = job
        if job_id and status.lower() in CHECKABLE:
            pending[downloader].setdefault(job_id, []).append(guid)

    async def reconcile(downloader, entries):
        active = {job_id for job_id in entries if (downloader.guid, job_id) in live}
        results = await transfer_outcomes(downloader, set(entries), active)
        for job_id, result in results.items():
            state.outcomes.update(dict.fromkeys(entries[job_id], result))

    await asyncio.gather(*(reconcile(d, entries) for d, entries in pending.items()))
    return state


def _label(parent, root):
    """Match the displayed show or artist prefix even for obfuscated releases."""

    def number(field):
        value = func.coalesce(field, 0)
        return case((value < 10, "0"), else_="") + cast(value, String)

    episode = (
        func.coalesce(root.title, parent.title)
        + " - S"
        + number(parent.sequence_number)
        + "E"
        + number(MediaItem.sequence_number)
        + " - "
        + MediaItem.title
    )
    song = MediaItem.media_type == MediaType.SONGS
    album = album_offer_clause()
    title = case(
        (episode_clause(), episode),
        (song & album, root.title + " - " + parent.title),
        (song, root.title + " - " + MediaItem.title),
        (album, parent.title + " - " + MediaItem.title),
    )
    return func.coalesce(title, MediaItem.title, Download.title)


def _ordered(query, params: QueueQuery, snapshot, group):
    order = params.order_by
    text = params.search.strip()
    label = Download.title
    if text or order in {"label", "total_bytes"}:
        query = query.outerjoin(Download.media_release_link).outerjoin(
            MediaReleaseLink.release
        )
    if text or order == "label":
        parent, root = aliased(MediaItem), aliased(MediaItem)
        query = (
            query.outerjoin(MediaRelease.media_item)
            .outerjoin(parent, MediaItem.parent_guid == parent.guid)
            .outerjoin(root, parent.parent_guid == root.guid)
        )
        label = _label(parent, root)
    if text or order == "downloader_name":
        query = query.outerjoin(Download.downloader)
    if text:
        fields = (
            label,
            Download.title,
            Download.type,
            MediaItem.title,
            Downloader.label,
            func.coalesce(User.first_name, "")
            + " "
            + func.coalesce(User.last_name, ""),
        )
        query = query.outerjoin(Download.started_by).where(
            or_(*(field.icontains(text, autoescape=True) for field in fields))
        )

    def metric(name, fallback):
        if snapshot is None:
            return fallback
        return func.coalesce(snapshot.c[name], fallback)

    progress = metric("progress", func.coalesce(Download.progress, 0))
    if order == "rank":
        rank = case(
            {name: i for i, name in enumerate(_GROUPS)}, value=group, else_=len(_GROUPS)
        )
        key = rank * 101 - case((group == "active", progress), else_=0)
    else:
        key = {
            "label": func.lower(label),
            "status": metric("state", func.lower(Download.status)),
            "created_at": Download.created_at,
            "progress": progress,
            "speed_bps": metric("speed_bps", func.coalesce(Download.speed_bps, 0)),
            "total_bytes": metric("total_bytes", func.coalesce(MediaRelease.size, 0)),
            "downloader_name": func.lower(Downloader.label),
        }[order]
    return query.order_by(key.desc() if params.order_desc else key)


def _revision(jobs: list[dict]) -> str:
    """Track membership and state independently of progress and display order."""
    states = sorted(
        (
            str(job["downloader_guid"]),
            job["id"] or job["name"],
            job["status"],
            bool(job.get("paused_by_queue")),
        )
        for job in jobs
    )
    return hashlib.blake2b(json.dumps(states).encode(), digest_size=16).hexdigest()


def _progress(overview: dict, jobs: list[dict], params: QueueQuery):
    running = [job for job in jobs if job["status"] == "downloading"]
    overview["processing_only"] = bool(running) and all(
        job.get("processing") and job["processing"]["phase"] != "recovering"
        for job in running
    )
    # A progress-only response is useful while membership is unchanged. For very
    # large active sets return a bounded page instead of the entire live queue.
    revision = _revision(jobs) if len(running) <= 100 else None
    overview["revision"] = revision
    if revision and revision == params.known_revision and params.page == 1:
        return {"overview": overview, "updates": running}

    return None


async def queue_page(db: AsyncSession, overview: dict, params: QueueQuery) -> dict:
    jobs = overview.pop("jobs")
    if params.user_guid:
        # A user panel lists only this account's jobs. The server-wide counters
        # and progress-only refresh belong to the separate administration queue.
        overview = {}
    elif updates := _progress(overview, jobs, params):
        return updates

    state = await _queue_state(db, jobs, params)
    snapshot = state.snapshot(db)
    group = _queue_group(snapshot)
    counts = dict.fromkeys(_GROUPS, 0)
    grouped = await db.execute(
        _with_snapshot(
            select(group, func.count()).select_from(Download).where(_scope(params)),
            snapshot,
        ).group_by(group)
    )
    counts.update(grouped.tuples().all())
    counts["all"] = sum(counts.values())
    query = _with_snapshot(select(Download).where(_scope(params)), snapshot)
    if params.group != "all":
        query = query.where(group == params.group)
    query = _ordered(query, params, snapshot, group)
    total = counts[params.group]
    if params.search.strip():
        total = (
            await db.scalar(
                select(func.count()).select_from(query.order_by(None).subquery())
            )
            or 0
        )
    query = query.offset((params.page - 1) * params.per_page).limit(params.per_page)
    items = await read_downloads(db, query, outcomes=state.outcomes)
    for row in items:
        saved = row["status"].lower()
        job = (
            state.live.get(UUID(row["guid"]))
            if saved in (*CHECKABLE, "pending")
            else None
        )
        row["live"] = job
        current = job["status"] if job else saved
        row["group"] = next(
            (name for name, states in _GROUPS.items() if current in states), "other"
        )
    return {"items": items, "total": total, "groups": counts, "overview": overview}
