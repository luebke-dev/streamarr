"""Games-library ingest: BIOS exclusion + platform rows at scan time.

Two defects made the games library unusable even with every ROM present:

* the scanner ingested BIOS/firmware images (they share the ROM extensions), so
  the library filled up with "titles" like ``scph1001``; and
* ingest only wrote an ``extra_data.platform`` hint, never a ``Platform`` row —
  and the platform picker, the "Platforms" page section and ``?platform_id=``
  filters all read the association table, so every platform surface was empty.

Both are locked here, against the real ROM-set directory layout.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from streamarr.modules.gaming.models.platform import Platform
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.libraries.services.library_scanner import LibraryScanner
from streamarr.modules.libraries.types.games import GameLibraryPlugin
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaType,
    media_platform_table,
)


def _rom_set(tmp_path):
    """A miniature multi-system ROM collection, BIOS files included."""
    root = tmp_path / "games"
    for rel, payload in {
        "roms/n64/Super Mario 64 (Europe).z64": b"rom",
        "roms/atari2600/Moon Patrol (1983) (CCE).bin": b"rom",
        "roms/megadrive/Sonic (Europe).md": b"rom",
        "roms/gamegear/Sonic (Europe).gg": b"rom",
        # Support data that must never become a game.
        "roms/bios/psx/scph1001.bin": b"bios",
        "roms/psx/BIOS Files/scph5502.bin": b"bios",
    }.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    return root


async def _games_library(db_session, root) -> Library:
    library = Library(
        name="Spiele",
        type="GAMES",
        plugin_id="games",
        path=str(root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()
    return library


async def _platforms_of(db_session, title: str) -> set[str]:
    item = (
        await db_session.execute(select(MediaItem).where(MediaItem.title == title))
    ).scalars().first()
    assert item is not None, f"expected an item titled {title!r}"
    rows = await db_session.execute(
        select(Platform.name)
        .join(media_platform_table, media_platform_table.c.platform_id == Platform.id)
        .where(media_platform_table.c.media_item_guid == item.guid)
    )
    return set(rows.scalars().all())


class TestScanSkipsSupportFiles:
    @pytest.mark.asyncio
    async def test_bios_files_are_not_discovered(self, tmp_path):
        root = _rom_set(tmp_path)

        discovered = await GameLibraryPlugin().scan_library(str(root))

        paths = {entry["path"] for entry in discovered}
        assert not any("/bios/" in p or "/BIOS Files/" in p for p in paths)
        assert len(discovered) == 4

    @pytest.mark.asyncio
    async def test_real_roms_still_discovered(self, tmp_path):
        root = _rom_set(tmp_path)

        discovered = await GameLibraryPlugin().scan_library(str(root))

        assert {entry["title"] for entry in discovered} == {
            "Super Mario 64",
            "Moon Patrol",
            "Sonic",
        }

    @pytest.mark.asyncio
    async def test_platform_comes_from_rom_set_directory(self, tmp_path):
        root = _rom_set(tmp_path)

        discovered = await GameLibraryPlugin().scan_library(str(root))

        by_ext = {entry["extension"]: entry["platform"] for entry in discovered}
        # The regression: .bin under atari2600/ is not a Mega Drive ROM.
        assert by_ext[".bin"] == "atari2600"
        assert by_ext[".md"] == "genesis"
        assert by_ext[".gg"] == "gamegear"
        assert by_ext[".z64"] == "n64"


class TestIngestPersistsPlatforms:
    @pytest.mark.asyncio
    async def test_reconcile_creates_platform_rows(self, db_session, tmp_path):
        root = _rom_set(tmp_path)
        library = await _games_library(db_session, root)
        discovered = await GameLibraryPlugin().scan_library(str(root))

        await LibraryScanner(db_session).reconcile(library, discovered)

        assert await _platforms_of(db_session, "Super Mario 64") == {"Nintendo 64"}
        assert await _platforms_of(db_session, "Moon Patrol") == {"Atari 2600"}

    @pytest.mark.asyncio
    async def test_reconcile_is_idempotent(self, db_session, tmp_path):
        root = _rom_set(tmp_path)
        library = await _games_library(db_session, root)
        discovered = await GameLibraryPlugin().scan_library(str(root))
        scanner = LibraryScanner(db_session)

        first = await scanner.reconcile(library, discovered)
        second = await scanner.reconcile(library, discovered)

        assert first.added == 4
        assert first.search_item_guids == set(first.media_item_guids)
        assert second.added == 0
        assert second.updated == 0
        assert not second.media_item_guids
        assert not second.search_item_guids
        # No duplicate association rows on a re-scan.
        assert await _platforms_of(db_session, "Super Mario 64") == {"Nintendo 64"}

    @pytest.mark.asyncio
    async def test_bios_never_becomes_a_media_item(self, db_session, tmp_path):
        root = _rom_set(tmp_path)
        library = await _games_library(db_session, root)
        discovered = await GameLibraryPlugin().scan_library(str(root))

        await LibraryScanner(db_session).reconcile(library, discovered)

        titles = set(
            (
                await db_session.execute(
                    select(MediaItem.title).where(
                        MediaItem.media_type == MediaType.GAMES
                    )
                )
            ).scalars().all()
        )
        assert not {t for t in titles if t.lower().startswith("scph")}

    @pytest.mark.asyncio
    async def test_platform_row_is_reused_across_games(self, db_session, tmp_path):
        root = _rom_set(tmp_path)
        (root / "roms/n64/Zelda (Europe).z64").write_bytes(b"rom")
        library = await _games_library(db_session, root)
        discovered = await GameLibraryPlugin().scan_library(str(root))

        await LibraryScanner(db_session).reconcile(library, discovered)

        rows = (
            await db_session.execute(
                select(Platform).where(Platform.name == "Nintendo 64")
            )
        ).scalars().all()
        assert len(rows) == 1

    @pytest.mark.asyncio
    async def test_retro_profile_still_stamped(self, db_session, tmp_path):
        root = _rom_set(tmp_path)
        library = await _games_library(db_session, root)
        discovered = await GameLibraryPlugin().scan_library(str(root))

        await LibraryScanner(db_session).reconcile(library, discovered)

        item = (
            await db_session.execute(
                select(MediaItem).where(MediaItem.title == "Super Mario 64")
            )
        ).scalars().first()
        assert item.extra_data["coordinator"]["profile"] == "retro"
        assert item.extra_data["platform"] == "n64"


@pytest.mark.asyncio
async def test_pc_support_binaries_are_not_roms(tmp_path):
    for name in (
        "PC/Game/fg-01.bin",
        "PC/Game/fg-optional-videos.bin",
        "pc/Game/index.BIN",
        "roms/psx/index.bin",
        "PC/Game/real.nes",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    games = await GameLibraryPlugin().scan_library(str(tmp_path))
    assert sorted(game["filename"] for game in games) == ["index.bin", "real.nes"]


@pytest.mark.asyncio
async def test_repeated_discovery_and_import_keep_one_rom(tmp_path, db_session, monkeypatch):
    from unittest.mock import AsyncMock

    from streamarr.modules.media.models.media import MediaFile

    root = tmp_path / "games"
    root.mkdir()
    rom = root / "One.nes"
    rom.write_bytes(b"one")
    library = await _games_library(db_session, root)
    plugin = GameLibraryPlugin()
    monkeypatch.setattr(plugin, "get_default_path", AsyncMock(return_value=str(root)))
    entries = await plugin.scan_library(str(root))
    result = await LibraryScanner(db_session).reconcile(library, entries + entries)
    assert (result.added, result.skipped) == (1, 1)
    item = (await db_session.scalars(select(MediaItem))).one()
    for _ in range(2):
        result = await plugin.handle_completed_download(
            download_context={"media_item": item}, files=[rom, rom], db=db_session
        )
        assert result["success"]
        assert result["files_imported"] == 1
    assert (await db_session.scalars(select(MediaFile))).one().file_path == str(rom)

    external = tmp_path / "Two.nes"
    external.write_bytes(b"two")
    for content, ok in [(b"two", True), (b"two", True), (b"new", False)]:
        external.write_bytes(content)
        result = await plugin.handle_completed_download(
            download_context={"media_item": item}, files=[external], db=db_session
        )
        assert result["success"] is ok
    assert (root / "roms/nes/One/Two.nes").read_bytes() == b"two"
    assert len((await db_session.scalars(select(MediaFile))).all()) == 2


@pytest.mark.asyncio
async def test_rom_batch_respects_other_owners_with_one_lookup(
    tmp_path, db_session, monkeypatch, test_db_engine
):
    from unittest.mock import AsyncMock

    from sqlalchemy import event

    from streamarr.modules.media.models.media import MediaFile

    root = tmp_path / "games"
    root.mkdir()
    plugin = GameLibraryPlugin()
    monkeypatch.setattr(plugin, "get_default_path", AsyncMock(return_value=str(root)))
    item = MediaItem(title="Selected", media_type=MediaType.GAMES)
    other = MediaItem(title="Another", media_type=MediaType.GAMES)
    db_session.add_all([item, other])
    await db_session.flush()
    files = [root / f"part{index}.nes" for index in range(25)]
    for path in files:
        path.write_bytes(b"test")
    db_session.add(
        MediaFile(media_item_guid=other.guid, file_path=str(files[0]), file_name=files[0].name)
    )
    await db_session.commit()
    queries = []

    def observe(_conn, _cursor, statement, *_args):
        if statement.lstrip().upper().startswith("SELECT") and "file_path" in statement:
            queries.append(statement)

    engine = test_db_engine.sync_engine
    event.listen(engine, "before_cursor_execute", observe)
    try:
        result = await plugin.handle_completed_download(
            download_context={"media_item": item}, files=files + files, db=db_session
        )
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert result["files_imported"] == 24
    assert len(queries) == 1
    assert "probe_data" not in queries[0]
    assert await db_session.scalar(
        select(MediaFile.media_item_guid).where(MediaFile.file_path == str(files[0]))
    ) == other.guid


@pytest.mark.asyncio
async def test_scan_groups_regional_names_only_with_a_main_title(tmp_path, db_session):
    root = tmp_path / "games"
    for path in [
        "roms/snes/One/One (USA).sfc",
        "roms/snes/One/One (Europe) (Rev 1).sfc",
        "roms/snes/One/Ichi (Japan).sfc",
        "roms/snes/Other/Two (USA).sfc",
        "roms/snes/Other/Three (USA).sfc",
        "roms/snes/One/Four (Disc 1).sfc",
    ]:
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"sample")
    library = await _games_library(db_session, root)
    for _ in range(2):
        scan = await GameLibraryPlugin().scan_library(str(root))
        assert sorted(row["title"] for row in scan) == ["Four", "One", "One", "One", "Three", "Two"]
        await LibraryScanner(db_session).reconcile(library, scan)
        assert sorted(await db_session.scalars(select(MediaItem.title))) == ["Four", "One", "Three", "Two"]


def test_new_imports_group_cartridges_only_and_never_follow_links(tmp_path):
    from streamarr.modules.libraries.types.games import _rom_targets, _store_rom

    source = tmp_path / "Example (Europe).sfc"
    source.write_bytes(b"sample")
    root = tmp_path / "games"
    root.mkdir()
    dest = root / "roms/snes/Example" / source.name
    assert _rom_targets([source], root, "Example") == {dest: source}
    assert next(iter(_rom_targets([source], root, "../outside"))).parent == root / "imported"
    other = root / "elsewhere"
    other.mkdir()
    (root / "roms").symlink_to(other, target_is_directory=True)
    assert _store_rom(source, dest, root) is None
    assert not list(other.iterdir())
