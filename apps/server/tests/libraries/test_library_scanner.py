from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.libraries.services.library_scanner import (
    LibraryScanIncompleteError,
    LibraryScanner,
)
from streamarr.modules.libraries.types.movies import MovieLibraryPlugin
from streamarr.modules.libraries.types.shows import ShowLibraryPlugin


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("plugin", "relative"),
    [
        (MovieLibraryPlugin(), "Example (2025).MKV"),
        (ShowLibraryPlugin(), "Example/Season 01/S01E01.mkv"),
    ],
)
async def test_rescan_only_probes_changed_video_files(db_session, tmp_path, plugin, relative):
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video")
    kind = plugin.get_library_type()
    library = Library(
        name=kind,
        type=kind,
        plugin_id=kind.lower(),
        path=str(tmp_path),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.flush()
    scanner = LibraryScanner(db_session)

    async def scan():
        return await scanner.reconcile(library, await plugin.scan_library(str(tmp_path)))

    first = await scan()
    row = (await db_session.scalars(select(MediaFile))).one()
    assert first.probe_file_guids == [str(row.guid)]
    targets = await db_session.scalars(select(MediaItem.guid))
    assert first.search_item_guids == {str(guid) for guid in targets}
    assert len(first.search_item_guids) == (3 if kind == "SHOWS" else 1)
    row.probe_data = '{"streams": []}'
    await db_session.commit()

    unchanged = await scan()
    assert row.format == "mkv"
    assert unchanged.updated == 0
    assert not unchanged.media_item_guids
    assert not unchanged.probe_file_guids
    assert not unchanged.search_item_guids

    path.write_bytes(b"new video")
    changed = await scan()
    assert changed.updated == 1
    assert changed.media_item_guids == first.media_item_guids
    assert changed.probe_file_guids == first.probe_file_guids
    assert changed.search_item_guids == first.search_item_guids
    assert row.file_size == len(b"new video")


@pytest.mark.parametrize("key", ["format", "ext", "extension"])
def test_scanner_compares_stored_format_with_normalized_value(key):
    row = MediaFile(format="mkv")
    assert not LibraryScanner._update_file(row, {key: ".mkv"})
    assert LibraryScanner._update_file(row, {key: ".mp4"})
    assert row.format == "mp4"
    assert not LibraryScanner._update_file(row, {key: "mp4"})


@pytest.mark.asyncio
async def test_reconcile_adds_idempotently_and_marks_removed(db_session, tmp_path):
    root = tmp_path / "movies"
    root.mkdir()
    path = root / "Arrival (2016).mkv"
    path.write_bytes(b"media")
    library = Library(
        name="Movies",
        type="MOVIES",
        plugin_id="movies",
        path=str(root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()

    scanner = LibraryScanner(db_session)
    discovered = [{"path": str(path), "title": "Arrival", "year": 2016, "size": 5}]
    first = await scanner.reconcile(library, discovered)
    second = await scanner.reconcile(library, discovered)

    assert first.added == 1
    assert second.added == 0
    assert await db_session.scalar(select(func.count(MediaFile.guid))) == 1
    item = (await db_session.execute(select(MediaItem))).scalar_one()
    assert item.media_type == MediaType.MOVIES
    assert item.availability_status == AvailabilityStatus.AVAILABLE
    media_file = (await db_session.execute(select(MediaFile))).scalar_one()
    assert media_file.library_guid == library.guid

    path.unlink()
    removed = await scanner.reconcile(library, [])
    await db_session.refresh(item)
    assert removed.removed == 1
    assert item.availability_status == AvailabilityStatus.UNKNOWN
    assert removed.search_item_guids == {str(item.guid)}


@pytest.mark.asyncio
async def test_reconcile_fails_closed_on_suspicious_empty_scan(db_session, tmp_path):
    root = tmp_path / "movies"
    root.mkdir()
    path = root / "Movie.mkv"
    path.write_bytes(b"media")
    library = Library(
        name="Movies",
        type="MOVIES",
        plugin_id="movies",
        path=str(root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    item = MediaItem(media_type=MediaType.MOVIES, title="Movie")
    db_session.add_all([library, item])
    await db_session.flush()
    db_session.add(
        MediaFile(
            media_item_guid=item.guid,
            library_guid=library.guid,
            file_path=str(path),
        )
    )
    await db_session.commit()

    with pytest.raises(LibraryScanIncompleteError):
        await LibraryScanner(db_session).reconcile(library, [])

    assert await db_session.scalar(select(func.count(MediaFile.guid))) == 1


@pytest.mark.asyncio
async def test_reconcile_rejects_paths_outside_library(db_session, tmp_path):
    root = tmp_path / "movies"
    root.mkdir()
    outside = tmp_path / "outside.mkv"
    outside.write_bytes(b"media")
    library = Library(
        name="Movies",
        type="MOVIES",
        plugin_id="movies",
        path=str(root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()

    result = await LibraryScanner(db_session).reconcile(
        library, [{"path": str(outside), "title": "Outside"}]
    )

    assert result.skipped == 1
    assert await db_session.scalar(select(func.count(MediaFile.guid))) == 0


@pytest.mark.asyncio
async def test_reconcile_assigns_episode_hierarchy(db_session, tmp_path):
    root = tmp_path / "shows"
    path = root / "Severance" / "Season 01" / "S01E02.mkv"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"media")
    library = Library(
        name="Shows",
        type="SHOWS",
        plugin_id="shows",
        path=str(root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()

    await LibraryScanner(db_session).reconcile(
        library,
        [
            {
                "path": str(path),
                "show_name": "Severance",
                "season": 1,
                "episode": 2,
                "episode_end": 3,
            }
        ],
    )

    items = (await db_session.execute(select(MediaItem))).scalars().all()
    by_type = {item.media_type: item for item in items}
    assert by_type[MediaType.SEASONS].parent_guid == by_type[MediaType.SHOWS].guid
    assert by_type[MediaType.EPISODES].parent_guid == by_type[MediaType.SEASONS].guid
    assert by_type[MediaType.EPISODES].sequence_number == 2
    assert by_type[MediaType.EPISODES].extra_data["episode_end"] == 3


@pytest.mark.asyncio
async def test_reconcile_uses_existing_episode_numbers_and_updates_ancestors(
    db_session, tmp_path
):
    root = tmp_path / "shows"
    path = root / "Severance" / "Season 01" / "S01E02.mkv"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"media")
    library = Library(
        name="Shows",
        type="SHOWS",
        plugin_id="shows",
        path=str(root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    show = MediaItem(media_type=MediaType.SHOWS, title="Severance")
    db_session.add_all([library, show])
    await db_session.flush()
    season = MediaItem(
        media_type=MediaType.SEASONS,
        title="First Season",
        parent_guid=show.guid,
        sequence_number=1,
    )
    db_session.add(season)
    await db_session.flush()
    episode = MediaItem(
        media_type=MediaType.EPISODES,
        title="Good News About Hell",
        parent_guid=season.guid,
        sequence_number=2,
    )
    db_session.add(episode)
    await db_session.commit()

    scanner = LibraryScanner(db_session)
    await scanner.reconcile(
        library,
        [{"path": str(path), "show_name": "Severance", "season": 1, "episode": 2}],
    )

    assert await db_session.scalar(select(func.count(MediaItem.guid))) == 3
    media_file = (await db_session.execute(select(MediaFile))).scalar_one()
    assert media_file.media_item_guid == episode.guid
    for item in (show, season, episode):
        await db_session.refresh(item)
        assert item.availability_status == AvailabilityStatus.AVAILABLE

    path.unlink()
    await scanner.reconcile(library, [])
    for item in (show, season, episode):
        await db_session.refresh(item)
        assert item.availability_status == AvailabilityStatus.UNKNOWN


@pytest.mark.asyncio
async def test_reconcile_preserves_file_identity_across_rename(db_session, tmp_path):
    root = tmp_path / "movies"
    root.mkdir()
    original = root / "Arrival (2016).mkv"
    original.write_bytes(b"media")
    library = Library(
        name="Movies",
        type="MOVIES",
        plugin_id="movies",
        path=str(root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()
    scanner = LibraryScanner(db_session)

    await scanner.reconcile(library, [{"path": str(original), "title": "Arrival"}])
    media_file = (await db_session.execute(select(MediaFile))).scalar_one()
    original_guid = media_file.guid

    renamed = root / "Arrival (2016) - 4K.mkv"
    original.rename(renamed)
    renamed.write_bytes(b"updated media")
    result = await scanner.reconcile(
        library, [{"path": str(renamed), "title": "Arrival"}]
    )
    media_file = (await db_session.execute(select(MediaFile))).scalar_one()

    assert result.added == 0
    assert result.updated == 1
    assert result.removed == 0
    assert media_file.guid == original_guid
    assert media_file.file_size == len(b"updated media")
    assert media_file.file_path == str(renamed)


@pytest.mark.asyncio
async def test_reconcile_scopes_removal_to_physical_root(db_session, tmp_path):
    first_root = tmp_path / "movies-a"
    second_root = tmp_path / "movies-b"
    first_root.mkdir()
    second_root.mkdir()
    first_path = first_root / "Arrival.mkv"
    second_path = second_root / "Alien.mkv"
    first_path.write_bytes(b"first")
    second_path.write_bytes(b"second")
    library = Library(
        name="Movies",
        type="MOVIES",
        plugin_id="movies",
        path=str(first_root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()
    scanner = LibraryScanner(db_session)

    await scanner.reconcile(
        library, [{"path": str(first_path), "title": "Arrival"}], root_path=first_root
    )
    await scanner.reconcile(
        library, [{"path": str(second_path), "title": "Alien"}], root_path=second_root
    )
    first_path.unlink()
    result = await scanner.reconcile(library, [], root_path=first_root)
    remaining = (await db_session.execute(select(MediaFile))).scalars().all()

    assert result.removed == 1
    assert [row.file_path for row in remaining] == [str(second_path)]
    assert remaining[0].library_root == str(second_root)


@pytest.mark.asyncio
async def test_reconcile_imports_local_nfo_ids_and_locks(db_session, tmp_path):
    root = tmp_path / "movies"
    folder = root / "Arrival (2016) [tmdbid-329865]"
    folder.mkdir(parents=True)
    path = folder / "Arrival (2016) [tmdbid-329865].mkv"
    path.write_bytes(b"media")
    path.with_suffix(".nfo").write_text(
        """<movie><title>Arrival Local</title><plot>Local plot</plot>"
        "<uniqueid type=\"imdb\">tt2543164</uniqueid>"
        "<lockedfields>Name|Overview</lockedfields></movie>""",
        encoding="utf-8",
    )
    library = Library(
        name="Movies",
        type="MOVIES",
        plugin_id="movies",
        path=str(root),
        enabled=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db_session.add(library)
    await db_session.commit()

    await LibraryScanner(db_session).reconcile(
        library, [{"path": str(path), "title": "Arrival", "year": 2016}]
    )
    item = (await db_session.execute(select(MediaItem))).scalar_one()
    external_ids = (await db_session.execute(select(MediaExternalId))).scalars().all()

    assert item.title == "Arrival Local"
    assert item.description == "Local plot"
    assert set(item.extra_data["locked_fields"]) == {"description", "title"}
    assert item.extra_data["metadata_provenance"]["title"] == "local"
    assert {(row.provider, row.external_id) for row in external_ids} == {
        ("imdb", "tt2543164"),
        ("tmdb", "329865"),
    }


class TestShowResolutionByProviderId:
    """A series folder carries its own identity; the title is only a fallback."""

    @pytest.mark.asyncio
    async def test_an_id_in_the_folder_wins_over_a_differing_title(self, db_session):
        from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
        from streamarr.modules.libraries.services.library_scanner import LibraryScanner

        # What an *arr import leaves behind: the plain title, plus the id.
        show = MediaItem(media_type=MediaType.SHOWS, title="The Walking Dead")
        db_session.add(show)
        await db_session.flush()
        db_session.add(
            MediaExternalId(
                media_item=show, provider="tvdb", external_id="153021"
            )
        )
        await db_session.flush()

        scanner = LibraryScanner(db_session)
        resolved = await scanner._resolve_show("The Walking Dead (2010) [tvdbid-153021]")

        # Without the id lookup the year in the folder name makes the titles
        # differ, and the scan would start a second copy of the same series.
        assert resolved.guid == show.guid

    @pytest.mark.asyncio
    async def test_a_new_show_keeps_the_ids_from_its_folder(self, db_session):
        from sqlalchemy import select

        from streamarr.modules.media.models.media import MediaExternalId, MediaType
        from streamarr.modules.libraries.services.library_scanner import LibraryScanner

        scanner = LibraryScanner(db_session)
        show = await scanner._resolve_show("Severance (2022) [tvdbid-371980]")

        assert show.title == "Severance (2022)"
        stored = (
            await db_session.execute(
                select(MediaExternalId).where(
                    MediaExternalId.media_item_guid == show.guid
                )
            )
        ).scalars().all()
        assert {(e.provider, e.external_id) for e in stored} == {("tvdb", "371980")}

    @pytest.mark.asyncio
    async def test_the_same_folder_resolves_to_one_show_across_scans(self, db_session):
        from streamarr.modules.libraries.services.library_scanner import LibraryScanner

        scanner = LibraryScanner(db_session)
        first = await scanner._resolve_show("Devs (2020) [tvdbid-359274]")
        second = await scanner._resolve_show("Devs (2020) [tvdbid-359274]")
        assert first.guid == second.guid

    @pytest.mark.asyncio
    async def test_a_renamed_show_is_still_found_by_its_id(self, db_session):
        from streamarr.modules.libraries.services.library_scanner import LibraryScanner

        scanner = LibraryScanner(db_session)
        show = await scanner._resolve_show("Das Damengambit (2020) [tvdbid-374305]")
        # A metadata refresh routinely rewrites the title to the localised one.
        show.title = "The Queen's Gambit"
        await db_session.flush()

        assert (
            await scanner._resolve_show("Das Damengambit (2020) [tvdbid-374305]")
        ).guid == show.guid

    @pytest.mark.asyncio
    async def test_a_folder_without_ids_still_matches_on_title(self, db_session):
        from streamarr.modules.media.models.media import MediaItem, MediaType
        from streamarr.modules.libraries.services.library_scanner import LibraryScanner

        show = MediaItem(media_type=MediaType.SHOWS, title="Some Series")
        db_session.add(show)
        await db_session.flush()

        scanner = LibraryScanner(db_session)
        assert (await scanner._resolve_show("Some Series")).guid == show.guid

    @pytest.mark.asyncio
    async def test_an_id_already_held_elsewhere_is_not_duplicated(self, db_session):
        from sqlalchemy import func, select

        from streamarr.modules.media.models.media import MediaExternalId, MediaItem, MediaType
        from streamarr.modules.libraries.services.library_scanner import LibraryScanner

        # (provider, external_id) is globally unique, so a movie holding the
        # same id must not make the scan fail on an integrity error.
        other = MediaItem(media_type=MediaType.MOVIES, title="Unrelated")
        db_session.add(other)
        await db_session.flush()
        db_session.add(
            MediaExternalId(
                media_item=other, provider="imdb", external_id="tt0903747"
            )
        )
        await db_session.flush()

        scanner = LibraryScanner(db_session)
        show = await scanner._resolve_show("Breaking Bad (2008) [imdbid-tt0903747]")

        assert show.guid != other.guid
        count = await db_session.scalar(
            select(func.count())
            .select_from(MediaExternalId)
            .where(MediaExternalId.external_id == "tt0903747")
        )
        assert count == 1


@pytest.mark.asyncio
async def test_movie_scan_reuses_translated_title_by_file_or_folder_id(
    db_session, tmp_path
):
    scanner = LibraryScanner(db_session)
    film = MediaItem(title="The translated title", media_type=MediaType.MOVIES)
    db_session.add(film)
    await db_session.flush()
    db_session.add(
        MediaExternalId(
            media_item=film, provider="imdb", external_id="tt1234567"
        )
    )
    await db_session.commit()
    folder = tmp_path / "Original title (2018) {imdb-tt1234567}"
    folder.mkdir()
    for path in (
        folder / "Original title.mkv",
        tmp_path / "Alternative (2018) {imdb-tt1234567}.mkv",
    ):
        path.write_bytes(b"movie")
        found = await scanner._resolve_item(
            "MOVIES", {"title": "Original title", "year": 2018}, path, root=tmp_path
        )
        assert found.guid == film.guid
        assert found.title == "The translated title"
    assert (await db_session.scalars(select(MediaItem))).one() == film
    assert (
        await db_session.scalars(select(MediaExternalId))
    ).one().external_id == "tt1234567"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("Movie {imdb-tt1234567}/Movie {imdb-tt1234567}.mkv", {"imdb": "tt1234567"}),
        ("Movie {tmdb-321} [imdbid-tt1234567]", {"tmdb": "321", "imdb": "tt1234567"}),
        ("Show [tvdbid-123] {tvdb-567}", {}),
        ("Series {TVDB-938}", {"tvdb": "938"}),
        ("Quality [1080p] [tmdb-123} {imdb-tt99] {imdb-tt1/a} [tmdbid-]", {}),
    ],
)
def test_local_provider_ids_preserve_exact_identifiers(path, expected):
    from streamarr.modules.metadata.providers.local import provider_ids_from_name

    assert provider_ids_from_name(path) == expected
