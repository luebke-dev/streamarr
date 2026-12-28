"""Synthetic PC packages through the real routes, worker and access checks."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.models.installations import GameBuild
from streamarr.modules.gaming.routes import coordinator as games
from streamarr.modules.gaming.routes import installations as routes
from streamarr.modules.gaming.services import container_profiles as cp
from streamarr.modules.gaming.services import coordinator, game_offerings
from streamarr.modules.gaming.services.installs import (
    manager,
    queue,
    sessions,
    storage,
    worker,
)
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media import MediaService

PIN = "sha256:" + "d" * 64
API = "/api/coordinator/installations"
PLAN = {"method": "portable", "runner": "linux", "trusted": True, "verified_list": True}
DRAFT = {
    "executable": "game",
    "arguments": ["-window"],
    "saves": ["Save"],
    "mods": ["Mods"],
}
SETUP = {
    **PLAN,
    "method": "installer",
    "runner": "wine",
    "main": {"executable": "Setup.exe"},
    "components": ["voice-selective-de.bin"],
    "required": ["part1.bin", "part2.bin"],
    "working_bytes": 2048,
}
LIVE = {
    "alive": True,
    "viewed": True,
    "peers": 1,
    "agent": False,
    "age": 12,
    "frame": True,
    "program_ready": True,
}


@pytest.fixture(name="flow")
async def installation_flow(client, admin_headers, db_session, tmp_path, monkeypatch):
    now = datetime.now(UTC)
    row = Library(
        name="Games",
        type="GAMES",
        plugin_id="games",
        path="/games",
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    game = MediaItem(
        guid=uuid4(),
        title="Starter",
        media_type="GAMES",
        extra_data={"custom": "preserved"},
    )
    db_session.add_all(
        [row, game, game_offerings._builtin("linux"), game_offerings._builtin("wine")]
    )
    await db_session.commit()
    monkeypatch.setattr(cp, "GAMES_LIBRARY_CONTAINER", str(tmp_path))
    root = tmp_path / "shared"
    root.mkdir(mode=0o700)
    monkeypatch.setattr(storage, "ROOT", root)
    monkeypatch.setattr(storage, "RESERVE", 0)
    folder = manager.inbox() / "starter"
    folder.mkdir(parents=True)
    (folder / "game").write_bytes(b"\x7fELFdemo")
    (folder / "asset.dat").write_text("asset")
    node = runners.Host(
        policy=runners.Stored(id="default"),
        url="https://unused.invalid",
        secret="fixture" * 10,
    )
    monkeypatch.setattr(runners, "by_id", AsyncMock(return_value=node))
    monkeypatch.setattr(runners, "hosts", AsyncMock(return_value=[node]))
    monkeypatch.setattr(routes, "_wake", AsyncMock())
    monkeypatch.setattr(MediaService, "metadata_committed", AsyncMock())
    start = AsyncMock(
        side_effect=lambda **kw: {"session_id": uuid4().hex[:16], "runner_pin": PIN}
    )
    monkeypatch.setattr(coordinator, "launch_session", start)
    monkeypatch.setattr(games, "launch_session", start)
    status = AsyncMock(return_value=dict(LIVE))
    monkeypatch.setattr(sessions, "status", status)
    monkeypatch.setattr(
        coordinator, "stop_session", AsyncMock(return_value={"status": "stopped"})
    )
    monkeypatch.setattr(coordinator, "release_session", AsyncMock())
    monkeypatch.setattr(
        coordinator,
        "installation_snapshots",
        AsyncMock(return_value=([], {"default"}, [])),
    )
    package = SimpleNamespace(
        game=game, folder=folder, start=start, live=status, db=db_session
    )
    return Flow(client, admin_headers, package)


class Flow:
    def __init__(self, client, admin_headers, package):
        self.client, self.headers, self.package = client, admin_headers, package

    async def begin(self, release="1", **overrides):
        body = {
            "game": str(self.package.game.guid),
            "release": release,
            "directory": "starter",
            **overrides,
        }
        response = await self.client.post(API, json=body, headers=self.headers)
        assert response.status_code == 200, response.text[:300]
        self.guid = UUID(response.json()["id"])
        self.url = f"{API}/{self.guid}"
        return await self.detail()

    async def receive(self, folder):
        """Pass the same completed download twice to the real import hook."""
        pkg = self.package
        db = pkg.db
        release = SimpleNamespace(guid=uuid4(), title="Test package")
        download = SimpleNamespace(
            guid=uuid4(),
            user_guid=None,
            import_receipt={
                "path": str(folder),
                "files": [f.name for f in folder.iterdir()],
            },
        )
        job = await queue.receive(db, pkg.game, download, release)
        await db.commit()
        assert (await queue.receive(db, pkg.game, download, release)).guid == job.guid
        await db.commit()
        self.guid = job.guid
        self.url = f"{API}/{self.guid}"
        await self.detail()
        assert self.details["phase"] == "waiting"
        return job

    async def detail(self):
        response = await self.client.get(self.url, headers=self.headers)
        assert response.status_code == 200, response.text[:300]
        await self.package.db.refresh(self.package.game)
        self.details = response.json()
        self.version = {k: self.details[k] for k in ("version", "attempt")}
        return self.details

    async def action(self, action, expect=200, **body):
        response = await self.client.post(
            self.url + "/actions",
            headers=self.headers,
            json={**self.version, "action": action, "confirmed": True, **body},
        )
        assert response.status_code == expect, response.text[:300]
        if expect != 200:
            return response.json()["detail"]
        await self.detail()
        return self.details["phase"]

    async def run(self, *, now=False):
        if now:
            job = await self.package.db.get(
                GameBuild, self.guid, populate_existing=True
            )
            job.due_at = queue.now()
            await self.package.db.commit()
        assert await worker.work_once(self.package.db, self.guid)
        await self.detail()
        assert self.details["phase"] != "failed", self.details["reason"]
        return self.details["phase"]

    async def check(self, draft=DRAFT):
        for index in range(2):
            assert await self.action("test", draft=draft) == "testing"
            assert self.package.start.call_args.kwargs["app_id"].startswith("guest:")
            assert self.package.start.call_args.kwargs["build"]["phase"] == "test"
            assert await self.action("confirm_test") == (
                "review" if index else "tested"
            )
        assert self.details["checks"] == 2
        a, b = self.package.start.await_args_list[-2:]
        assert a.kwargs["app_id"] != b.kwargs["app_id"]
