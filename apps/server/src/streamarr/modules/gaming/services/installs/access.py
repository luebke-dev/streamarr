"""Enforce every seat, including parked sessions and a change of party controller."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from streamarr.modules.gaming.models.installations import (
    BuildPlayer,
    BuildSeat,
    GameBuild,
    StoreLibrary,
)
from streamarr.modules.gaming.services import container_profiles as cp
from streamarr.modules.gaming.services import coordinator, launchers, store_libraries
from streamarr.modules.gaming.services.game_offerings import offered_platforms
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_access import (
    require_game_stream_access,
    require_media_play_access,
)
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService
from streamarr.shared.extra_data import load_extra_data

from . import engines, queue, sessions
from .contracts import Sharing
from .storage import InstallError


def reference(game) -> UUID | None:
    data = load_extra_data(game)
    if not isinstance(data, dict) or not isinstance(
        profile := data.get("coordinator"), dict
    ):
        return None
    if "managed_build" not in profile:
        return None
    try:
        return UUID(str(profile["managed_build"]))
    except ValueError:
        raise HTTPException(409, "installation_changed") from None


async def guard_profile(db, guid, extra) -> None:
    """A general metadata patch must not detach or forge a verified build."""
    game = await db.get(MediaItem, guid, with_for_update=True, populate_existing=True)
    if not game:
        return
    current = load_extra_data(game).get("coordinator")
    requested = extra.get("coordinator") if isinstance(extra, dict) else None
    if requested == current:
        return
    if reference(game) or (
        isinstance(requested, dict) and "managed_build" in requested
    ):
        raise HTTPException(409, "installation_changed")


async def store_access(db, job, user, permissions) -> bool:
    # A private scan is neither a licence nor authority to launch. An admin
    # must independently confirm the exact edition for this account.
    if not await launchers.permitted(db, user, permissions):
        return False
    profile = (await launchers.active_profiles(db)).get(job.source)
    row = await db.get(StoreLibrary, (user.guid, job.source), populate_existing=True)
    if (
        not profile
        or not launchers.has_inventory(profile, launchers.BY_KEY[job.source])
        or not row
        or row.binding != launchers.binding_id(profile, launchers.BY_KEY[job.source])
        or not store_libraries.recent(row)
        or await store_libraries.logout_event(row)
    ):
        return False
    return any(
        game.get("ref") == job.product and game.get("access") in {"owned", "shared"}
        for game in row.games
    )


async def restriction(db, job, user, permissions, *, guest=False) -> str | None:
    rules = Sharing.model_validate(job.plan.get("sharing", {}))
    if guest and job.plan.get("runner") == "proton":
        return "proton_guest"
    if rules.requires_separate_installation:
        return "separate_installation"
    if "pc" not in await offered_platforms(db, permissions):
        return "platform_disabled"
    if rules.players and user.guid not in rules.players:
        return "edition_restricted"
    if job.source in store_libraries.SUPPORTED:
        if guest:
            return "personal_account"
        if (
            not rules.players
            or not rules.seats
            or not await store_access(db, job, user, permissions)
        ):
            return "verify_store"
    return None


async def allowed_recipient(db, game, job, owner: UUID) -> bool:
    user = await db.get(User, owner, populate_existing=True)
    if not user or not user.is_active:
        return False
    permissions = await PermissionService(db).resolve_user_permissions(owner)
    try:
        require_game_stream_access(permissions)
        require_media_play_access(user, permissions, game)
    except HTTPException:
        return False
    return (await restriction(db, job, user, permissions)) is None


async def read_build(db, game, *, lock=False) -> GameBuild | None:
    guid = reference(game)
    if not guid:
        return None
    job = await db.get(
        GameBuild, guid, populate_existing=True, with_for_update=lock or None
    )
    if (
        not job
        or job.game_guid != game.guid
        or job.phase != "published"
        or job.profile != load_extra_data(game).get("coordinator")
    ):
        raise HTTPException(409, "installation_changed")
    return job


async def authorized(db, game, job, user, permissions, *, guest=False) -> None:
    if reason := await restriction(db, job, user, permissions, guest=guest):
        raise HTTPException(403, reason)
    require_game_stream_access(permissions)
    require_media_play_access(user, permissions, game)


async def configure(db, game, config, user, permissions, *, guest=False):
    """The player can never choose a lower-level bind, executable, slot or phase."""
    if not (job := await read_build(db, game)):
        return
    await authorized(db, game, job, user, permissions, guest=guest)
    try:
        image = await engines.check(db, job)
    except InstallError as exc:
        raise HTTPException(409, str(exc)) from None
    if (
        image != config["docker_image"]
        or config.get("app_mounts")
        or config["state_scope"] != "game"
        or config.get("launcher_binding")
        or config["profile_name"] != job.profile["profile"]
    ):
        raise HTTPException(409, "runner_changed")

    # Use exactly the isolated, tested environment. Preserve the runner's
    # administrative resource caps without inheriting launcher credentials.
    environment = {
        k: v for k, v in config.get("app_env", {}).items() if k in cp.RUNNER_LIMITS
    }
    environment.update(job.profile["env"])
    if not guest:
        player = await db.get(BuildPlayer, (job.guid, user.guid))
        if player:
            environment["STREAMARR_MOD_GENERATION"] = str(player.generation)
    config.update(
        build=job.guid, build_host=job.host, platform="pc", app_env=environment
    )
    if job.evidence["policy"]["saves"]:
        config["save_storage"] = {"folders": ["streamarr-saves"]}


async def reserved(db, job) -> int:
    # A store seat limit also covers older versions, other languages and
    # rollback candidates. The game lock serializes updates and reservations.
    where = (
        GameBuild.game_guid == job.game_guid,
        GameBuild.source == job.source,
        GameBuild.product == job.product,
    )
    return (
        await db.scalar(
            select(func.count())
            .select_from(BuildSeat)
            .join(GameBuild, GameBuild.guid == BuildSeat.build)
            .where(*where)
        )
        or 0
    )


async def reserve(db, game, build, user, permissions, *, guest):
    if not build:
        return None, {}
    current = await db.get(
        MediaItem, game.guid, with_for_update=True, populate_existing=True
    )
    if not current or reference(current) != build:
        raise HTTPException(409, "installation_changed")
    job = await read_build(db, current, lock=True)
    if not job:
        raise HTTPException(409, "installation_changed")
    await authorized(db, current, job, user, permissions, guest=guest)
    rules = Sharing.model_validate(job.plan["sharing"])
    if rules.seats and await reserved(db, job) >= rules.seats:
        raise HTTPException(409, "no_build_seat")
    ticket = BuildSeat(guid=uuid4(), owner=user.guid, build=job.guid)
    db.add(ticket)
    options = {"build": sessions.build_request(job, "play"), "target_host": job.host}
    await db.commit()
    return ticket, options


async def attach(db, seat, session_id):
    if seat is None:
        return
    owner = str(seat.owner)
    seat.session_id = session_id
    try:
        await db.commit()
    except BaseException:
        await coordinator.stop_session(session_id, user_id=owner, end=True)
        await coordinator.release_session(session_id)
        raise


async def release(db, sid):
    # Ordinary session shutdown can complete without a history or party write,
    # for example when the cache entry has already expired.
    removed = await db.scalar(
        delete(BuildSeat).where(BuildSeat.session_id == sid).returning(BuildSeat.guid)
    )
    if removed:
        await db.commit()


async def check_member(db, sid, user_id):
    job = await db.scalar(
        select(GameBuild)
        .join(BuildSeat, BuildSeat.build == GameBuild.guid)
        .where(BuildSeat.session_id == sid)
    )
    if job is None:
        return
    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(403, "edition_restricted")
    permissions = await PermissionService(db).resolve_user_permissions(user_id)
    # Stream approval and time checks already run at the party/owner boundary.
    if reason := await restriction(db, job, user, permissions):
        raise HTTPException(403, reason)


async def reconcile(db, *, required_host=None) -> None:
    """A missing Redis key is not evidence that a parked version can be removed."""
    rows, responded, _ = await coordinator.installation_snapshots()
    if required_host is not None and required_host not in responded:
        raise InstallError("host_unavailable")
    pinned = list(
        (
            await db.execute(
                select(BuildSeat, GameBuild.host, GameBuild.attempt).join(
                    GameBuild, GameBuild.guid == BuildSeat.build
                )
            )
        ).all()
    )
    live = {(row["runner_id"], row["session_id"]) for row in rows}
    expiry = queue.now() - timedelta(minutes=5)
    # A running container can appear in Docker before launch_session returns.
    # Do not invent a second seat or guess which of several guests is connecting.
    attaching = set()
    known = set()
    for seat, host, attempt in pinned:
        if seat.session_id:
            known.add((host, seat.session_id))
        elif seat.created_at >= expiry:
            attaching.add((host, attempt, seat.owner))
        if (
            host in responded
            and (host, seat.session_id) not in live
            and seat.created_at < expiry
        ):
            await db.execute(
                delete(BuildSeat).filter_by(guid=seat.guid, session_id=seat.session_id)
            )
    # Recover a launch that reached Docker but lost its database acknowledgement.
    for row in rows:
        host = row["runner_id"]
        if (host, row["session_id"]) in known:
            continue
        try:
            attempt = UUID(row["build_attempt"])
            player = UUID(row["user_id"])
        except (KeyError, ValueError, TypeError):
            continue
        if (host, attempt, player) in attaching:
            continue
        selected = await db.scalar(
            select(GameBuild.guid).filter_by(attempt=attempt, host=host)
        )
        if selected:
            await db.execute(
                insert(BuildSeat)
                .values(
                    guid=uuid4(),
                    build=selected,
                    owner=player,
                    session_id=row["session_id"],
                )
                .on_conflict_do_nothing(index_elements=["session_id"])
            )
    await db.flush()


async def reset_mods(db, game, user, permissions):
    job = await read_build(db, game, lock=True)
    if not job or not job.evidence["policy"]["mods"]:
        raise HTTPException(404, "mods_unavailable")
    await authorized(db, game, job, user, permissions)
    if await db.scalar(
        select(BuildSeat.guid).filter_by(build=job.guid, owner=user.guid).limit(1)
    ):
        raise HTTPException(409, "build_busy")
    generation = uuid4()
    await db.execute(
        insert(BuildPlayer)
        .values(build=job.guid, owner=user.guid, generation=generation)
        .on_conflict_do_update(
            index_elements=["build", "owner"], set_={"generation": generation}
        )
    )
    await db.commit()


async def drop_reservation(db, seat):
    """Only a definitive refusal can release an unacknowledged launch immediately."""
    if seat is None:
        return
    if not db.is_active:
        await db.rollback()
        return
    await db.execute(delete(BuildSeat).filter_by(guid=seat.guid, session_id=None))
    await db.commit()
