"""No real launchers, accounts, display, credentials or game files involved."""

import json
import os
import sqlite3
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from streamarr.integrations.launchers.agent import write_report
from streamarr.integrations.launchers.catalog import BY_KEY
from streamarr.integrations.launchers.inventory import (
    FILENAME,
    MAX_BYTES,
    Installation,
    decode,
    encode,
    read_report,
)
from streamarr.integrations.launchers.scanner import scan


def _write(path: Path, data: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)
    return path


def test_steam_ignores_partial_downloads_runtimes_accounts_and_links(tmp_path):
    steam = tmp_path / ".local/share/Steam/steamapps"
    folder = tmp_path / "extra"
    _write(
        steam / "libraryfolders.vdf",
        f'"libraryfolders" {{ "1" {{ "path" "{folder}" }} }}',
    )
    for location, app, name, flags in (
        (steam, 12, "New", 4),
        (steam, 13, "Downloading", 1024),
        (steam, 14, "Not installed", 1),
        (steam, 228980, "Internal", 4),
        (folder / "steamapps", 15, "Other", 4),
    ):
        _write(
            location / f"appmanifest_{app}.acf",
            f'"AppState" {{ "appid" "{app}" "name" "{name}" "StateFlags" "{flags}" }}',
        )
    (steam / "appmanifest_9.acf").symlink_to(steam / "appmanifest_12.acf")
    os.mkfifo(steam / "appmanifest_7.acf")
    with patch(
        "streamarr.integrations.steam.library._collect_owned_app_ids",
        side_effect=AssertionError,
    ):
        assert scan(BY_KEY["steam"], tmp_path) == [
            Installation("steam", "12", "New"),
            Installation("steam", "15", "Other"),
        ]


def _lutris(root):
    db = root / ".local/share/lutris/pga.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    with con:
        con.execute(
            "CREATE TABLE games (id integer primary key, name, slug, installed)"
        )
        con.executemany(
            "INSERT INTO games VALUES (?, ?, ?, ?)",
            [
                (1, "Battle.net", "battlenet", 1),
                (2, "Uninstalled", "a", 0),
                (3, "Local title", "b", 1),
                (4, "Epic Games Launcher", "epic-games-store", 1),
            ],
        )
    con.close()
    return db


def test_lutris_reads_only_installed_games_without_changing_database(tmp_path):
    db = _lutris(tmp_path)
    before = db.read_bytes()
    for key in ("lutris", "battlenet"):
        assert scan(BY_KEY[key], tmp_path) == [
            Installation("lutris", "3", "Local title")
        ]
    assert db.read_bytes() == before


def test_heroic_uses_local_install_records_not_the_account_library(tmp_path):
    games = tmp_path / "example/games"
    games.mkdir(parents=True)
    base = tmp_path / ".config/heroic"
    _write(
        base / "legendaryConfig/legendary/installed.json",
        json.dumps(
            {
                "SomeGame": {"title": "Game A", "install_path": str(games)},
                "Other": {"title": "Removed", "install_path": str(games / "removed")},
                "AddOn": {
                    "title": "A pack",
                    "is_dlc": True,
                    "install_path": str(games),
                },
            }
        ),
    )
    _write(
        base / "gog_store/installed.json",
        json.dumps(
            {
                "installed": [
                    {"appName": "312", "name": "Game B", "install_path": str(games)}
                ]
            }
        ),
    )
    _write(
        base / "nile_config/nile/installed.json",
        json.dumps([{"id": "110", "title": "Game C", "path": str(games)}]),
    )
    found = scan(BY_KEY["heroic"], tmp_path)
    assert [g.title for g in found] == ["Game A", "Game B", "Game C"]
    assert [g.direct_env()["HEROIC_STARTUP_FLAGS"] for g in found] == [
        "heroic://launch/legendary/SomeGame",
        "heroic://launch/gog/312",
        "heroic://launch/nile/110",
    ]


def test_prism_instances_require_a_manifest(tmp_path):
    base = tmp_path / ".local/share/PrismLauncher/instances"
    _write(base / "pack 1/instance.cfg", "name=My first pack")
    _write(base / "pack 1/mmc-pack.json", "{}")
    _write(base / "--help/instance.cfg", "name=Ignore")
    _write(base / "--help/mmc-pack.json", "{}")
    _write(base / "unfinished/instance.cfg", "name=Incomplete")
    [game] = scan(BY_KEY["prismlauncher"], tmp_path)
    assert game.title == "My first pack"
    assert game.direct_env() == {"STREAMARR_PRISM_INSTANCE": "pack 1"}


@pytest.mark.parametrize(
    ("key", "filename", "content", "title"),
    [
        ("battlenet", "Games/World of Warcraft/Data/content", "", "World of Warcraft"),
        (
            "gog-galaxy",
            "GOG Games/Title/goggame-1.info",
            '{"gameId":1,"name":"Title","playTasks":[{}]}',
            "Title",
        ),
        (
            "epic-games-store",
            "ProgramData/Epic/EpicGamesLauncher/Data/Manifests/a.item",
            '{"AppName":"abc","DisplayName":"Test","LaunchExecutable":"game.exe"}',
            "Test",
        ),
        ("ea-app", "Program Files/EA Games/EA title/game.exe", "", "EA title"),
        (
            "ubisoft-connect",
            "Program Files (x86)/Ubisoft/Ubisoft Game Launcher/games/Test/bin64/Main.exe",
            "",
            "Test",
        ),
        (
            "rockstar-games-launcher",
            "Program Files/Rockstar Games/A Game/Game.exe",
            "",
            "A Game",
        ),
        (
            "itchio",
            "users/retro/AppData/Roaming/itch/apps/An Example/.itch/receipt.json.gz",
            "",
            "An Example",
        ),
    ],
)
def test_store_records_open_the_store_without_exporting_paths(
    key, filename, content, title, tmp_path
):
    prefix = tmp_path / "Games/test/drive_c"
    _write(prefix / filename, content)
    if key == "battlenet":
        _write(prefix / "Games/World of Warcraft/.build.info", "Active!DEC:1\n1")
    launcher = BY_KEY[key]
    [game] = scan(launcher, tmp_path)
    assert game.title == title
    assert game.direct_env() is None
    assert os.fsencode(tmp_path) not in encode(launcher, [game])


def test_existing_rom_files_and_playlists_only(tmp_path):
    rom = _write(tmp_path / "ROMs/nes/Game.nes")
    playlist = {
        "items": [
            {"path": str(rom), "label": "Game"},
            {"path": str(tmp_path / "missing.nes")},
        ]
    }
    _write(tmp_path / ".config/retroarch/playlists/Test.lpl", json.dumps(playlist))
    for key in ("es-de", "pegasus", "retroarch"):
        [game] = scan(BY_KEY[key], tmp_path)
        assert game.title == "Game"
        assert game.direct_env() is None


def test_untrusted_game_ids_and_titles_are_not_commands():
    launcher = BY_KEY["steam"]
    games = [
        Installation("steam", "12", "Example"),
        Installation("steam", "12", "Duplicate"),
        Installation("steam", "14", "Hidden\nfield"),
        Installation("lutris", "4", "Other profile"),
        Installation("steam", "1 --options", "extra"),
        Installation("steam", "٠١", "invalid"),
        Installation("steam", "4", "A" * 200),
        Installation("steam", "0", "no id"),
    ]
    data = encode(launcher, games)
    assert decode(launcher, data) == games[:1]
    assert decode(BY_KEY["lutris"], data) is None
    assert decode(launcher, b"{") is None
    assert decode(launcher, b"\xff") is None
    assert decode(launcher, data + b" " * MAX_BYTES) is None


def test_private_reports_are_atomic_bound_to_owner_and_reject_links(tmp_path):
    owner, binding = uuid4(), uuid4()
    launcher = BY_KEY["steam"]
    folder = tmp_path / "apps_state" / ".launcher_inventory" / str(owner) / str(binding)
    folder.mkdir(parents=True)
    game = Installation("steam", "1", "Game")
    write_report(folder, encode(launcher, [game]))
    assert read_report(tmp_path, owner, binding, launcher) == [game]
    assert read_report(tmp_path, uuid4(), binding, launcher) is None
    assert read_report(tmp_path, owner, uuid4(), launcher) is None
    write_report(folder, encode(launcher, []))
    assert read_report(tmp_path, owner, binding, launcher) == []
    other = tmp_path / "outside"
    (folder / FILENAME).rename(other)
    (folder / FILENAME).symlink_to(other)
    assert read_report(tmp_path, owner, binding, launcher) is None
    (folder / FILENAME).unlink()
    os.mkfifo(folder / FILENAME)
    assert read_report(tmp_path, owner, binding, launcher) is None
    alias = uuid4()
    (folder.parent / str(alias)).symlink_to(folder)
    assert read_report(tmp_path, owner, alias, launcher) is None
