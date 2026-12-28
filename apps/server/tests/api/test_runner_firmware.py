"""Test firmware management on throwaway mounts, never on a real library."""

import os

import pytest

from streamarr.modules.gaming.services import container_profiles as cp
from streamarr.modules.gaming.services import game_firmware as fw

BASE = "/api/game-runtimes/firmware"
BINARY = {"Content-Type": "application/octet-stream"}


@pytest.fixture
def bios(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "GAMES_LIBRARY_CONTAINER", str(tmp_path))
    monkeypatch.setenv("COORDINATOR_GAMES_LIBRARY_HOST", str(tmp_path))
    return tmp_path / cp.GAMES_BIOS_SUBDIR


async def test_protected_inventory_and_confirmed_install(
    client, user_headers, admin_headers, bios
):
    url = f"{BASE}/ps2?path=pcsx2/bios/console.bin"
    assert (await client.get(BASE, headers=user_headers)).status_code == 403
    assert (
        await client.put(url, headers=user_headers | BINARY, content=b"test")
    ).status_code == 403
    assert not bios.exists()

    async def inventory():
        response = await client.get(BASE, headers=admin_headers)
        assert response.status_code == 200 and str(bios) not in response.text
        return {row["platform"]: row for row in response.json()}

    info = await inventory()
    assert info["ps2"]["core"] == "pcsx2"
    assert info["ps2"]["groups"][0]["requirement"] == "required"
    assert info["psx"]["groups"][0]["requirement"] == "optional"
    assert info["megacd"]["groups"][0]["requirement"] == "conditional"
    assert info["ps2"]["missing"] and info["megacd"]["missing"]
    assert not info["psx"]["missing"] and not info["arcade"]["missing"]
    assert not info["ps2"]["groups"][0]["present"]
    headers = admin_headers | BINARY
    result = await client.put(url, headers=headers, content=b"test")
    assert result.status_code == 204
    file = bios / "ps2/pcsx2/bios/console.bin"
    assert file.read_bytes() == b"test"
    assert (await inventory())["ps2"]["groups"][0]["present"] == [
        "pcsx2/bios/console.bin"
    ]
    assert not (await inventory())["ps2"]["missing"]
    assert cp._system_mount("ps2")["ro"] is True

    conflict = await client.put(url, headers=headers, content=b"replacement")
    assert conflict.status_code == 409 and file.read_bytes() == b"test"
    confirmed = headers | {"If-Match": conflict.json()["detail"]["revision"]}
    assert (await client.put(url, headers=confirmed, content=b"")).status_code == 422
    assert file.read_bytes() == b"test"
    assert (await client.put(url, headers=confirmed, content=b"new")).status_code == 204
    assert (
        await client.put(url, headers=confirmed, content=b"again")
    ).status_code == 409
    assert file.read_bytes() == b"new"
    assert list(file.parent.iterdir()) == [file]


@pytest.mark.parametrize(
    "slug,name",
    [
        ("pc", "app.exe"),
        ("ps2", "/tmp/file"),
        ("ps2", "pcsx2/bios/../save.bin"),
        ("ps2", "pcsx2/bios/t.bin/other.bin"),
        ("ps2", "pcsx2/bios/.hidden.bin"),
        ("ps3", "PS3UPDAT.PUP.exe"),
        ("arcade", "fbneo/test.exe"),
        ("..", "firmware.bin"),
        ("psx", "scph-anything.bin"),
        ("ps2", "pcsx2/bios/t.sh"),
    ],
)
def test_predefined_slots_only(slug, name):
    with pytest.raises(ValueError):
        fw._validate_target(slug, name)


@pytest.mark.parametrize(
    "slug,path,expected",
    [
        ("ps3", "PS3UPDAT.PUP", (("ps3",), "PS3UPDAT.PUP")),
        ("ps2", "pcsx2/bios/Europe 2.BIN", (("ps2", "pcsx2", "bios"), "Europe 2.BIN")),
        ("psx", "scph1234.bin", (("psx",), "scph1234.bin")),
        (
            "xbox",
            "xemu/Complex_4627v1.03.bin",
            (("xbox", "xemu"), "Complex_4627v1.03.bin"),
        ),
    ],
)
def test_upload_slot_uses_manifest_directories(slug, path, expected):
    assert fw._validate_target(slug, path) == expected


def test_revision_only_matches_entries_in_the_selected_slot(tmp_path):
    folder = tmp_path / "bios"
    folder.mkdir()
    (tmp_path / "other.bin").write_bytes(b"other")
    (folder / "Console.BIN").write_bytes(b"first")
    with fw._directory(tmp_path, ("bios",)) as fd:
        assert fw._revision(fd, "../other.bin") is None
        assert fw._revision(fd, str(tmp_path / "other.bin")) is None
        assert fw._revision(fd, "console.bin") is None
        revision = fw._revision(fd, "Console.BIN")
        assert revision and fw._revision(fd, "Console.BIN") == revision
        (folder / "Console.BIN").write_bytes(b"changed")
        assert fw._revision(fd, "Console.BIN") != revision


async def test_stream_abort_symlinks_and_checksums_do_not_publish(bios):
    async def body(fail=False):
        yield b"test"
        if fail:
            raise ConnectionError

    async def save(slug, name, fail=False):
        await fw.install(bios.parents[1], cp.GAMES_BIOS_SUBDIR, slug, name, body(fail))

    with pytest.raises(ConnectionError):
        await save("ps3", "PS3UPDAT.PUP", True)
    assert not list((bios / "ps3").iterdir())
    with pytest.raises(ValueError):
        await save("3do", "panafz1.bin")
    assert not list((bios / "3do").iterdir())
    outside = bios.parent / "other"
    outside.mkdir()
    (bios / "ps2").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        await save("ps2", "pcsx2/bios/scph.bin")
    assert not list(outside.iterdir())
    file = outside / "game.bin"
    file.write_bytes(b"private")
    (bios / "ps3/PS3UPDAT.PUP").symlink_to(file)
    with pytest.raises(ValueError):
        await save("ps3", "PS3UPDAT.PUP")
    (bios / "ps3/PS3UPDAT.PUP").unlink()
    os.link(file, bios / "ps3/PS3UPDAT.PUP")
    with pytest.raises(ValueError):
        await save("ps3", "PS3UPDAT.PUP")
    assert file.read_bytes() == b"private"


def test_invalid_and_partial_systems_remain_visible(bios):
    folder = bios / "channel_f"
    folder.mkdir(parents=True)
    (folder / "sl31253.bin").write_bytes(b"test")
    (folder / "sl31254.bin").touch()
    assert fw.missing_system_files("channel_f", folder) == [
        "sl31254.bin",
        "sl90025.bin",
    ]
    assert fw.inspect_platform("channel_f", folder)["groups"][1]["invalid"] == [
        "sl31254.bin"
    ]
    assert fw.missing_system_files("psx", bios / "psx") == []
