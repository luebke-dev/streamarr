import os
from uuid import uuid4

from streamarr.modules.gaming.models.container_profile import ContainerProfile
from streamarr.modules.gaming.services import container_profiles
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)

URL = "/api/game-runtimes/audit"


async def test_game_audit_admin_only(client, user_headers):
    assert (await client.post(URL, headers=user_headers)).status_code == 403
    assert (await client.get(URL, headers=user_headers)).status_code == 403


async def test_game_audit(client, admin_headers, db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(container_profiles, "GAMES_LIBRARY_CONTAINER", str(tmp_path))
    retro = ContainerProfile(
        guid=uuid4(), name="retro", kind="libretro", docker_image="test"
    )
    pc = ContainerProfile(
        guid=uuid4(), name="launcher", kind="custom", docker_image="pc"
    )
    db_session.add_all([retro, pc])

    def game(title, filename=None, ref="retro", content=b"game"):
        obj = MediaItem(
            guid=uuid4(),
            title=title,
            media_type=MediaType.GAMES,
            availability_status=AvailabilityStatus.AVAILABLE,
            extra_data={"coordinator": {"profile": ref}},
        )
        db_session.add(obj)
        if filename:
            path = tmp_path / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            if content is not None:
                path.write_bytes(content)
            db_session.add(MediaFile(media_item_guid=obj.guid, file_path=str(path)))
        return obj

    game("Missing", "roms/missing.z64", content=None)
    game("First", "roms/first.nes")
    game("Copy", "roms/copy.nes")
    game("Variant", "roms/variant.nes", content=b"diff")
    game("Other", "roms/other.nes", ref="absent", content=b"other")
    game("Link", "roms/link.nes", content=None)
    os.link(tmp_path / "roms/first.nes", tmp_path / "roms/link.nes")
    game("Empty", "roms/empty.nes", content=b"")
    game("No core", "roms/example.xyz", content=b"unknown")
    game("No BIOS", "roms/ps2/example.iso", content=b"ps2")
    game("Support", "PC/Game/fg-01.bin")
    game("Orphan")
    game("PC", ref=str(pc.guid))
    game("PC2", ref=str(pc.guid))
    (tmp_path / "PC/Game/game.exe").write_bytes(b"exe")
    os.link(tmp_path / "PC/Game/game.exe", tmp_path / "PC/Game/linked.exe")
    (tmp_path / "PC/Game/link").symlink_to(tmp_path / "roms")
    steam = tmp_path / "PC/SteamLibrary/steamapps/common/Example"
    steam.mkdir(parents=True)
    (steam / "game").write_bytes(b"steam")
    await db_session.commit()
    response = await client.post(URL + "?verify=true", headers=admin_headers)
    assert response.status_code == 200
    assert str(tmp_path) not in response.text
    result = response.json()
    assert result["checked_at"] > 0
    assert (await client.get(URL, headers=admin_headers)).json() == result
    assert not result["incomplete"]
    issues = {issue["key"]: issue["count"] for issue in result["issues"]}
    for issue in (
        "missing",
        "profile",
        "support",
        "empty",
        "bios",
        "orphan",
        "duplicate",
        "identical",
        "core",
    ):
        assert issues[issue] == 1, (issue, issues)
    assert issues["external"] == 2
    platforms = {p["key"]: p for p in result["platforms"]}
    assert platforms["pc"]["count"] == 2
    assert platforms["pc"]["bytes"] == 12
    assert platforms["nes"]["bytes"] == 17
    assert (tmp_path / "PC/Game/fg-01.bin").exists()
    assert (tmp_path / "roms/copy.nes").exists()


def test_runner_storage_counts_shared_install_once_and_rejects_stale_data(
    tmp_path, monkeypatch
):
    import json
    from types import SimpleNamespace

    from streamarr.modules.gaming.services.game_audit import _runner_storage

    monkeypatch.setenv("COORDINATOR_STATE_DIR", str(tmp_path))
    rows = [
        SimpleNamespace(
            guid=uuid4(),
            profile="launcher",
            title=title,
            file_path=None,
            status=AvailabilityStatus.AVAILABLE,
        )
        for title in ("Part One", "Part Two", "Already on NAS")
    ]
    ids = [str(row.guid) for row in rows]
    group = {"source": "Lutris", "games": ids[:2], "bytes": 1033}
    path = tmp_path / "game-installations.json"
    path.write_text(
        json.dumps([group, group, {"source": "Steam", "games": ids[2:], "bytes": None}])
    )
    storage = []
    assert _runner_storage(rows, storage) == set(ids)
    assert len(storage) == 1
    assert storage[0]["bytes"] == 1033
    os.utime(path, (1, 1))
    assert not _runner_storage(rows, [])
    path.write_text("invalid json")
    assert not _runner_storage(rows, [])


def test_opera_bios_requires_supported_name_and_contents(tmp_path, monkeypatch):
    import hashlib

    from streamarr.modules.gaming.services.game_firmware import bios_file
    from streamarr.modules.gaming.services.game_platforms import OPERA_BIOS

    file = tmp_path / "panafz10.bin"
    file.write_bytes(b"fixture")
    assert not bios_file("3do", file)
    monkeypatch.setitem(
        OPERA_BIOS,
        file.name,
        hashlib.md5(b"fixture", usedforsecurity=False).hexdigest(),
    )
    assert bios_file("3do", file)
    renamed = file.rename(tmp_path / "other.bin")
    assert not bios_file("3do", renamed)


async def test_partial_scan_keeps_complete_report(client, admin_headers, monkeypatch):
    from unittest.mock import AsyncMock

    from streamarr.modules.gaming.services import game_audit

    scan = AsyncMock(side_effect=[{"incomplete": False}, {"incomplete": True}])
    monkeypatch.setattr(game_audit, "inspect_library", scan)
    full = await client.post(URL, headers=admin_headers)
    assert full.status_code == 200
    partial = await client.post(URL, headers=admin_headers)
    assert partial.json()["incomplete"]
    assert (await client.get(URL, headers=admin_headers)).json() == full.json()
