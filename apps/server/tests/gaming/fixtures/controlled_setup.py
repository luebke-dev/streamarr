"""Offline bridge between the real Wine fixture and the installer worker.

Only the HTTP transports and admin notification are doubles. All screens
and input belong to an isolated, self-authored test dialog.
"""

import asyncio
import base64
import io
import json
import secrets
import struct
import sys
from unittest.mock import patch
from uuid import uuid4

import httpx
from PIL import Image, ImageChops
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from streamarr.core.database import Base
from streamarr.modules.automation.models.assistant import AssistantSettings
from streamarr.modules.automation.services import assistant
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.models.installations import GameBuild
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.gaming.services.installs import agent, queue, storage
from streamarr.modules.users.models.user import User

SIZE = (1280, 720)


def screenshot(root):
    with storage._source(root / "reports", "window.bin") as (file, info):
        assert info.st_size <= 16 + 4 * SIZE[0] * SIZE[1]
        x, y, w, h = struct.unpack("<4I", file.read(16))
        assert x + w <= SIZE[0] and y + h <= SIZE[1]
        surface = Image.frombytes("RGB", (w, h), file.read(w * h * 4), "raw", "BGRX")
    screen = Image.new("RGB", SIZE)
    screen.paste(surface, (x, y))
    buf = io.BytesIO()
    screen.save(buf, "JPEG", quality=95)
    return buf.getvalue()


async def vision(method, url, *, payload, **_kwargs):
    """Locate the fixture's single green control in the request pixels."""
    assert method == "POST" and url == "https://example.invalid/v1/chat/completions"
    assert payload["model"] == "fixture" and "tools" not in payload
    context, encoded = payload["messages"][1]["content"]
    assert json.loads(context["text"])["selected"] == ["selective-de.bin"]
    image = base64.b64decode(encoded["image_url"]["url"].split(",")[1], validate=True)
    with Image.open(io.BytesIO(image)) as im:
        assert im.size == SIZE
        red, green, blue = im.split()
        control = ImageChops.subtract(green, ImageChops.lighter(red, blue))
        left, top, right, bottom = control.point(
            lambda c: 255 if c > 75 else 0
        ).getbbox()
    assert 255 < right - left < 350 and 50 < bottom - top < 95
    proposal = {
        "action": "click",
        "purpose": "install",
        "risk": "none",
        "x": (left + right) // 2,
        "y": (top + bottom) // 2,
    }
    return 200, {"choices": [{"message": {"content": json.dumps(proposal)}}]}


async def test_session(db, source, root):
    operator = uuid4()
    sid = uuid4().hex[:16]
    user = User(
        guid=operator,
        first_name="Fixture",
        last_name="Admin",
        email="offline@example.invalid",
        is_active=True,
        is_superuser=True,
    )
    model = AssistantSettings(
        id=1,
        config={
            "endpoint": "https://example.invalid/v1",
            "installation": {
                "enabled": True,
                "share_screenshots": True,
                "model": "fixture",
            },
        },
    )
    job = GameBuild(
        guid=source.guid,
        attempt=source.attempt,
        game_guid=uuid4(),
        session_id=sid,
        operator=operator,
        phase="installing",
        source="download",
        source_title="Test",
        source_path="/fixture",
        manifest={},
        edition="test",
        product="game",
        release="1",
        plan=source.plan,
        evidence=source.evidence,
        components=source.components,
    )
    db.add_all([user, model, job])
    await db.commit()
    await agent.begin(db, job)
    await db.commit()
    node = runners.Host(
        policy=runners.Stored(id="default"),
        url="https://runner.invalid",
        secret=secrets.token_hex(40),
    )
    signal = root / "control" / "fixture.json"
    calls = []

    async def transport(request):
        assert request.url.host == "runner.invalid" and request.headers[
            "Authorization"
        ].startswith("Bearer ")
        if request.url.path == f"/api/snapshot/{sid}":
            calls.append("observe")
            return httpx.Response(
                200, headers={"content-type": "image/jpeg"}, content=screenshot(root)
            )
        assert (
            request.url.path == f"/api/keyboard-mouse/{sid}"
            and request.method == "POST"
        )
        body = json.loads(request.content)
        assert not signal.exists() and not body.get("keys")
        mouse = body["mouse"]
        assert mouse["buttons"] == [0]
        clicks = [round(mouse[k] * (SIZE[i] - 1)) for i, k in enumerate("xy")]
        calls.append("click")
        tmp = signal.with_suffix(".tmp")
        tmp.write_text(json.dumps(clicks))
        tmp.chmod(0o644)
        tmp.rename(signal)
        return httpx.Response(200, json={"status": "released"})

    http = httpx.AsyncClient

    def stub(**kwargs):
        return http(transport=httpx.MockTransport(transport), **kwargs)

    async with stub() as client:
        with (
            patch.object(assistant, "pinned_json", side_effect=vision) as inference,
            patch.object(coordinator, "session_host", return_value=node),
            patch.object(coordinator, "get_pinned_async_client", return_value=client),
            patch.object(httpx, "AsyncClient", side_effect=stub),
            patch.object(queue, "notify_review") as review,
        ):
            await agent.observe(db, job, {"agent": True, "peers": 0, "frame": True})
            assert not signal.exists() and job.phase == "input_review"
            review.assert_awaited_once()
            inference.assert_awaited_once()
            approval = job.agent["input"]["approval"]
            await agent.approve_input(db, job, approval)
            await db.commit()
            try:
                await agent.approve_input(db, job, approval)
            except storage.InstallError as e:
                assert str(e) == "approval_changed"
            else:
                raise AssertionError("Replayed approval")
            assert calls == ["observe", "observe", "click"] and signal.exists()
            sys.stdout.write(
                "OK zero peers, Wine dialog decoded, two frame checks, one reviewed click, replay rejected\n"
            )


async def approve(job, future):
    root = storage.folder(job.attempt, setup=True)
    async with asyncio.timeout(90):
        while not (root / "reports" / "window.bin").exists():
            if future.done():
                future.result()
                raise RuntimeError("Installer did not open")
            await asyncio.sleep(0.2)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[
                    User.__table__,
                    GameBuild.__table__,
                    AssistantSettings.__table__,
                ],
            )
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await test_session(db, job, root)
    finally:
        await engine.dispose()
