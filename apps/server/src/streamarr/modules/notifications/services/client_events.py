"""Invalidations for scoped clients. No raw device events or control channel."""

import asyncio
import contextlib
import time
from dataclasses import dataclass, field
from uuid import UUID

from fastapi import HTTPException, WebSocket, WebSocketDisconnect

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.redis_event import get_redis_event_service
from streamarr.modules.integrations.services.scopes import (
    ACTIVITY,
    GAME_STATUS,
    PERSONAL,
)
from streamarr.modules.integrations.services.tokens import authenticate

_RECHECK_AFTER = 60


@dataclass
class Changes:
    games: bool
    wakeup: asyncio.Event = field(default_factory=asyncio.Event)
    latest: dict[str, tuple[tuple, float, float]] = field(default_factory=dict)

    async def receive(self, message: dict) -> None:
        kind = message.get("event")
        if kind == "device_playback":
            if not self._transition(message.get("data") or {}):
                return
        elif kind == "game_sessions_changed":
            if not self.games:
                return
        elif kind not in {"devices_changed", "device_revoked"}:
            return
        self.wakeup.set()

    def _transition(self, data: dict) -> bool:
        """Skip recurring position updates during normal playback."""
        device = str(data.get("device_id", ""))
        state = (
            data.get("media_guid"),
            bool(data.get("is_playing")),
            data.get("volume"),
        )
        now = time.monotonic()
        try:
            position = float(data.get("position_seconds") or 0)
        except (ValueError, TypeError):
            position = 0.0
        previous = self.latest.get(device)
        if len(self.latest) >= 128 and device not in self.latest:
            self.latest.clear()
        self.latest[device] = (state, position, now)
        if previous is None or state != previous[0] or data.get("queue_changed"):
            return True
        expected = previous[1] + (now - previous[2] if state[1] else 0)
        return bool(state[0] and abs(position - expected) > 4)


async def _auth(socket: WebSocket, token: str) -> tuple[UUID, bool] | None:
    try:
        # Never reserve a database connection for the lifetime of a WebSocket.
        async with sessionmanager.session() as db:
            credentials = await authenticate(db, socket, token, PERSONAL, touch=False)
            if credentials and ACTIVITY in credentials.grant.scopes:
                return credentials.user.guid, GAME_STATUS in credentials.grant.scopes
    except HTTPException:
        return None
    return None


async def _pump(socket: WebSocket, token: str, changes: Changes) -> None:
    while True:
        try:
            await asyncio.wait_for(changes.wakeup.wait(), timeout=_RECHECK_AFTER)
            # Collapse a burst of simultaneous device and player updates.
            await asyncio.sleep(0.25)
        except TimeoutError:
            pass
        changed = changes.wakeup.is_set()
        changes.wakeup.clear()
        if not await _auth(socket, token):
            await socket.close(code=4401)
            return
        if changed:
            await socket.send_json({"event": "changed"})


async def stream_changes(socket: WebSocket, token: str) -> None:
    identity = await _auth(socket, token)
    if not identity:
        await socket.close(code=4401)
        return
    owner, games = identity
    changes = Changes(games)
    service = get_redis_event_service()
    channel = f"user:{owner}"
    await service.subscribe(channel, changes.receive)
    try:
        await socket.accept()
        await socket.send_json({"event": "ready"})
        # The stream is receive-only. A data frame cannot issue any command.
        read = asyncio.create_task(socket.receive())
        write = asyncio.create_task(_pump(socket, token, changes))
        try:
            done, _ = await asyncio.wait(
                (read, write), return_when=asyncio.FIRST_COMPLETED
            )
            if write in done:
                await write
            elif (await read)["type"] == "websocket.receive":
                await socket.close(code=1008)
        finally:
            for task in (read, write):
                task.cancel()
            await asyncio.gather(read, write, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    finally:
        with contextlib.suppress(ConnectionError):
            await service.unsubscribe(channel, changes.receive)
