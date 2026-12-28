"""One private setup or smoke-test session at a time, never in the player's history."""

from __future__ import annotations

import asyncio
import re
import time
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException

from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.link.services.cloud import game_ice

from . import engines, recipe, storage
from .storage import InstallError

SETUP_LIMIT = 3 * 3600
TEST_LIMIT = 15 * 60
KEYBOARD_LAYOUT = "us"


def owner(job) -> str:
    return f"setup-{job.attempt.hex}"


def grant(job, *, review: bool = False) -> coordinator.SetupAccess:
    if (
        not job.session_id
        or not job.agent.get("grant")
        or job.phase != ("input_review" if review else "installing")
        or job.agent["expires"] <= time.time()
    ):
        raise InstallError("grant_expired")
    return coordinator.SetupAccess(
        job.attempt, UUID(job.agent["grant"]), job.session_id
    )


def build_request(job, phase: str) -> dict:
    key = "input" if phase == "setup" else "version"
    data = {
        "attempt": str(job.attempt),
        "phase": phase,
        "stamp": job.evidence[key]["stamp"],
    }
    if phase != "setup" and job.evidence.get("policy", {}).get("writable"):
        data["private_data"] = True
    if pin := job.plan.get("runner_pin"):
        data["runner_pin"] = pin
    elif phase == "play":
        raise InstallError("test_incomplete")
    if phase == "setup" and job.agent.get("grant"):
        seconds = int(job.agent["expires"] - time.time())
        if not 0 < seconds <= SETUP_LIMIT:
            raise InstallError("grant_expired")
        data.update(grant=job.agent["grant"], seconds=seconds)
    return data


async def require_idle(host: str, attempt: UUID) -> None:
    try:
        rows, checked, _ = await coordinator.installation_snapshots()
    except runners.Unavailable:
        raise InstallError("host_unavailable") from None
    if host not in checked:
        raise InstallError("host_unavailable")
    if any(
        row["build_attempt"] == str(attempt) and row["runner_id"] == host
        for row in rows
    ):
        raise InstallError("build_busy")


async def launch(db, job, *, setup: bool) -> None:
    if job.session_id:
        raise InstallError("already_started")
    if setup:
        await require_idle(job.host, job.attempt)
    await engines.check(db, job)
    deadline = int(time.time()) + (SETUP_LIMIT if setup else TEST_LIMIT)
    env = (
        (await asyncio.to_thread(recipe.setup, job, deadline))
        if setup
        else job.profile["env"]
    )
    try:
        data = await coordinator.launch_session(
            user_id=owner(job),
            app_id="guest:" + uuid4().hex,
            title="Streamarr Setup" if setup else "Streamarr Verification",
            media_id=str(job.game_guid),
            platform="pc",
            runtime_profile="gow-app",
            docker_image=job.plan["image"],
            fresh=True,
            target_host=job.host,
            app_env=env,
            keyboard_layout=KEYBOARD_LAYOUT,
            width=1280,
            height=720,
            fps=30,
            bitrate_kbps=5000,
            controllers=1,
            build=build_request(job, "setup" if setup else "test"),
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 412:
            raise InstallError("runner_outdated") from None
        raise
    except coordinator.ProfileInUse:
        raise InstallError("build_busy") from None
    sid, identity, host = data["session_id"], owner(job), job.host
    job.session_id = sid
    job.phase = ("installing" if job.agent else "manual") if setup else "testing"
    job.evidence = {**job.evidence, "deadline": deadline}
    # Never store a bearer or a WebRTC credential. A validated admin can
    # request a fresh short-lived socket ticket for this exact session.
    try:
        # Only the trusted broker can attest which image was actually run.
        pin = data.get("runner_pin")
        if (
            not isinstance(pin, str)
            or not re.fullmatch(r"(?:local-)?sha256:[0-9a-f]{64}", pin)
            or job.plan.get("runner_pin", pin) != pin
        ):
            raise InstallError("runner_changed")
        job.plan = {**job.plan, "runner_pin": pin}
        await db.commit()
    except BaseException:
        await coordinator.stop_session(
            sid, user_id=identity, end=True, node=await runners.by_id(host)
        )
        await coordinator.release_session(sid)
        raise


async def status(job, *, takeover: bool = False) -> dict:
    if not job.session_id:
        raise InstallError("no_session")
    sid = job.session_id
    current = await coordinator.get_session_record(sid)
    if not current:
        # Redis can be flushed or expire before a long setup finishes. Query
        # only the pinned host with the attempt's synthetic identity first.
        node = await runners.by_id(job.host)
        response = await coordinator.session_command(
            owner(job), sid, "installation", {"takeover": takeover}, node=node
        )
        await coordinator.record_session(
            user_id=owner(job),
            session_id=sid,
            media_id=str(job.game_guid),
            runner_id=job.host,
            platform="pc",
        )
        return response
    if current.get("user_id") != owner(job) or current.get("runner_id") != job.host:
        raise InstallError("session_changed")
    return await coordinator.session_command(
        owner(job), sid, "installation", {"takeover": takeover}
    )


async def stop(job, *, require_exit: bool = True) -> None:
    if not job.session_id:
        return
    sid = job.session_id
    try:
        response = await coordinator.stop_session(
            sid, user_id=owner(job), end=True, node=await runners.by_id(job.host)
        )
        if response.get("status") != "stopped" and not (
            not require_exit and response.get("status") == "absent"
        ):
            raise InstallError("shutdown_unknown")
    except httpx.HTTPStatusError as exc:
        # The runtime, not a missing session or a proxy 404, must confirm exit.
        raise InstallError("shutdown_unknown") from exc
    await coordinator.release_session(sid)
    job.session_id = None


async def ticket(job, actor: UUID, *, via_link: bool) -> dict:
    if job.operator != actor or not job.session_id or job.agent.get("grant"):
        raise HTTPException(403, "takeover_required")
    result = await status(job)
    if result.get("agent") or not result.get("alive"):
        raise InstallError("session_changed")
    node = await runners.by_id(job.host)
    sid = job.session_id
    identity = owner(job)
    return {
        "session_id": sid,
        "keyboard_layout": KEYBOARD_LAYOUT,
        "websocket_url": coordinator.session_websocket_url(sid, node.id),
        "ws_ticket": node.token(identity, "coordinator:ws", minutes=1, session_id=sid),
        "ice_servers": await game_ice(identity, sid, None, via_link=via_link) or [],
    }


async def confirm_finished(job) -> None:
    report = await asyncio.to_thread(storage.setup_report, job.attempt)
    if (
        report["state"] != "finished"
        or job.agent.get("pending")
        or job.agent.get("proposal")
    ):
        raise InstallError("verification_pending")
    live = await status(job, takeover=True)
    if not live["alive"]:
        raise InstallError("session_changed")
    await stop(job)
    if (await asyncio.to_thread(storage.setup_report, job.attempt)) != report:
        raise InstallError("changed_package")


async def confirm_test(job, *, manual=True) -> None:
    live = await status(job)
    if (
        not live["alive"]
        or not live["frame"]
        or live.get("program_ready") is not True
        or live["age"] < 5
        or (manual and not live["peers"] and not live.get("viewed"))
    ):
        raise InstallError("test_incomplete")
    proof = {
        "session": job.session_id,
        "signature": recipe.test_key(job),
        "age": live["age"],
        "manual": manual,
    }
    await stop(job)
    checks = job.evidence.get("checks", [])
    if any(check["session"] == proof["session"] for check in checks):
        raise InstallError("test_incomplete")
    job.evidence = {**job.evidence, "checks": [*checks, proof], "viewed": False}
    job.phase = "review" if checks else "tested"
