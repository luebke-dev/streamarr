"""One title-wide search, followed by at most one explicitly chosen transfer."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from streamarr.modules.acquisition import tasks
from streamarr.modules.acquisition.services.release_search import ReleaseSearchService
from streamarr.modules.downloads.clients.base import PLAY_NOW
from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.tasks import add_download
from streamarr.modules.gaming.models.platform import Platform
from streamarr.modules.gaming.services import container_profiles as cp
from streamarr.modules.gaming.services.game_platforms import SUPPORTED_PLATFORMS
from streamarr.modules.gaming.services.game_releases import game_releases
from streamarr.modules.indexers.clients.nab import NabIndexer
from streamarr.modules.indexers.models.indexer import Indexer, IndexerCategory
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.modules.playback.services.availability import check_availability

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def catalog_game(db_session, monkeypatch):
    item = MediaItem(
        title="Star Meadow",
        media_type=MediaType.GAMES,
        platforms=[Platform(name="Super Nintendo")],
    )
    db_session.add_all(
        [
            item,
            Downloader(
                guid=uuid4(),
                type="usenet_downloader",
                host="http://usenet-downloader:3000",
                label="Usenet",
            ),
        ]
    )
    await db_session.commit()
    await cp.create(
        db_session,
        name="retro",
        kind="libretro",
        docker_image="example.invalid/retro:test",
    )
    for task in (
        tasks.search_media_item_releases,
        tasks.auto_download_media_item,
        add_download,
    ):
        monkeypatch.setattr(task, "kiq", AsyncMock())
    monkeypatch.setattr(
        "streamarr.infrastructure.messaging.redis_event.get_redis_event_service",
        lambda: AsyncMock(),
    )
    return item


def release(game, name, kind="nzb", *, rejected=False, blocked=False):
    row = MediaRelease(
        guid=uuid4(),
        media_item_guid=game.guid,
        title="Star Meadow " + name,
        size=1_048_576,
        publish_date=datetime.now(UTC),
        blacklisted_reason="failed" if rejected else None,
    )
    if kind:
        row.links = [
            MediaReleaseLink(
                guid=uuid4(),
                link_type=kind,
                link="https://example.invalid/release",
                blacklisted_reason="failed" if blocked else None,
            )
        ]
    return row


@pytest.mark.parametrize("kind", ["torznab", "newznab"])
async def test_game_search_is_title_wide_then_uses_only_selected_offer(
    kind, db_session, catalog_game, client, user_headers, test_user, monkeypatch
):
    db, game = db_session, catalog_game
    db.add(
        Indexer(
            guid=uuid4(),
            label="Game catalog",
            type=kind,
            host="https://example.invalid",
            api_key="fixture",
            categories=[
                IndexerCategory(
                    guid=uuid4(),
                    category_type="game",
                    label=str(cid),
                    newznab_category_id=cid,
                )
                for cid in (1000, 4050)
            ],
        )
    )
    if kind == "torznab":
        db.add(
            Downloader(
                guid=uuid4(),
                type="torrent_downloader",
                host="http://torrent-downloader:3000",
                label="Torrent",
            )
        )
    await db.commit()
    request = AsyncMock(
        return_value={
            "channel": {
                "item": [
                    {
                        "title": "Star.Meadow." + slug,
                        "link": "https://example.invalid/" + slug,
                        "size": 1048576,
                    }
                    for slug in ("SNES", "N64", "PC", "Switch")
                ]
                + [
                    {"title": title, "link": "https://example.invalid/no"}
                    for title in (
                        "Unrelated adventure",
                        "Star.Meadow.PS2.DLC",
                        "Star.Meadow.PC.Soundtrack",
                    )
                ]
            }
        }
    )
    monkeypatch.setattr(NabIndexer, "_request", request)
    availability_url = f"/api/media/{game.guid}/availability"
    first = await client.get(availability_url, headers=user_headers)
    assert first.json()["status"] == "searching"
    search = tasks.search_media_item_releases.kiq
    search.assert_awaited_once()
    assert search.await_args.args == (str(game.guid), str(test_user.guid))
    from streamarr.modules.acquisition.services import search_dispatch

    await ReleaseSearchService(db).search_and_store_releases(str(game.guid))
    await search_dispatch.finished(game.guid, search.await_args.kwargs["search_ticket"])
    request.assert_awaited_once_with(
        function="search", params={"q": game.title, "cat": "1000,4050"}
    )
    assert len((await db.scalars(select(MediaRelease))).all()) == 4
    second = await client.get(availability_url, headers=user_headers)
    assert second.json()["status"] == "downloadable"
    choices = (
        await client.get(
            f"/api/coordinator/platforms/{game.guid}", headers=user_headers
        )
    ).json()
    assert {p["platform"] for p in choices} == {"n64", "snes", "pc", "switch"}
    assert all(p["release_available"] and not p["downloaded"] for p in choices)
    assert {p["platform"] for p in choices if p["can_launch"]} == {"n64", "snes"}
    assert await db.scalar(select(Download)) is None
    tasks.auto_download_media_item.kiq.assert_not_awaited()
    add_download.kiq.assert_not_awaited()

    for invalid in ("ps3", "unlisted"):
        bad = await client.post(
            f"/api/play/{game.guid}?game_platform={invalid}", headers=user_headers
        )
        assert bad.json()["status"] == "unavailable"
    assert await db.scalar(select(Download)) is None
    for _ in range(2):
        response = await client.post(
            f"/api/play/{game.guid}?game_platform=n64", headers=user_headers
        )
        assert response.json()["status"] == "downloading", response.text
    job = (await db.scalars(select(Download))).one()
    assert job.title == "Star.Meadow.N64"
    assert job.priority == PLAY_NOW
    assert job.user_guid == test_user.guid
    add_download.kiq.assert_awaited_once()
    request.assert_awaited_once()


async def test_no_download_for_rejected_missing_or_incompatible_links(
    db_session, catalog_game, test_user, client, user_headers
):
    db, game = db_session, catalog_game
    db.add_all(
        [
            release(game, "N64", None),
            release(game, "PC", rejected=True),
            release(game, "PS3", blocked=True),
            release(game, "SNES", "torrent"),
            release(game, "NES", "unknown"),
        ]
    )
    await db.commit()
    assert not await game_releases(db, game.guid)
    assert not await cp.available_platforms(db, game)
    action = await client.post(
        f"/api/play/{game.guid}?game_platform=n64", headers=user_headers
    )
    assert action.json()["status"] == "searching"
    from streamarr.modules.acquisition.services import search_dispatch

    search = tasks.search_media_item_releases.kiq
    assert (await check_availability(db, game, test_user.guid)).status == "searching"
    search.assert_awaited_once()
    await search_dispatch.finished(game.guid, search.await_args.kwargs["search_ticket"])
    state = await check_availability(db, game, test_user.guid)
    assert state.status == "unavailable"
    game.last_searched_at = datetime.now(UTC) - timedelta(hours=25)
    await db.commit()
    assert (await check_availability(db, game, test_user.guid)).status == "searching"
    assert tasks.search_media_item_releases.kiq.await_count == 2
    assert await db.scalar(select(Download)) is None
    add_download.kiq.assert_not_awaited()


async def test_local_and_explicit_start_bypass_search(
    db_session, catalog_game, game_media, test_user, tmp_path
):
    path = tmp_path / "example.sfc"
    path.touch()
    db_session.add(
        MediaFile(
            file_path=str(path), file_name=path.name, media_item_guid=catalog_game.guid
        )
    )
    await db_session.commit()
    for item in (catalog_game, game_media):
        assert (
            await check_availability(db_session, item, test_user.guid)
        ).status == "available"
    tasks.search_media_item_releases.kiq.assert_not_awaited()


async def test_game_download_respects_request_mode(
    db_session, catalog_game, client, user_headers, test_user, monkeypatch
):
    db_session.add(release(catalog_game, "N64"))
    await db_session.commit()
    monkeypatch.setattr(
        "streamarr.modules.acquisition.services.policy.instant",
        AsyncMock(return_value=False),
    )
    assert (
        await check_availability(db_session, catalog_game, test_user.guid)
    ).status == "request"
    r = await client.post(
        f"/api/play/{catalog_game.guid}?game_platform=n64", headers=user_headers
    )
    assert r.json()["status"] == "request"
    assert not await cp.available_platforms(db_session, catalog_game)
    tasks.search_media_item_releases.kiq.assert_not_awaited()
    add_download.kiq.assert_not_awaited()


async def test_untagged_release_requires_one_unambiguous_platform(
    db_session, catalog_game
):
    db_session.add(release(catalog_game, "(Europe)"))
    await db_session.commit()
    assert set(await game_releases(db_session, catalog_game.guid)) == {"snes"}
    catalog_game.platforms.append(Platform(name="Nintendo 64"))
    await db_session.commit()
    assert not await game_releases(db_session, catalog_game.guid)


async def test_discovery_covers_every_supported_platform(db_session, catalog_game):
    db_session.add_all([release(catalog_game, slug) for slug in SUPPORTED_PLATFORMS])
    await db_session.commit()
    assert (
        set(await game_releases(db_session, catalog_game.guid)) == SUPPORTED_PLATFORMS
    )


@pytest.mark.parametrize(
    "slug,suffix", [("pc", ".exe"), ("pc", ".zip"), ("switch", ".xci"), ("n64", ".z64")]
)
async def test_import_only_launches_an_explicitly_configured_runtime(
    slug,
    suffix,
    db_session,
    catalog_game,
    client,
    user_headers,
    test_user,
    tmp_path,
    monkeypatch,
):
    from streamarr.modules.gaming.services.game_platforms import PC_PACKAGE
    from streamarr.modules.libraries.types.games import GameLibraryPlugin

    db, game = db_session, catalog_game
    lib = tmp_path / "library"
    lib.mkdir()
    installer = tmp_path / ("Title" + suffix)
    installer.write_bytes(b"synthetic test fixture")
    other = tmp_path / "wrong.nes"
    other.touch()
    row = release(game, slug)
    db.add(row)
    await db.commit()
    monkeypatch.setattr(cp, "GAMES_LIBRARY_CONTAINER", str(lib))
    plugin = GameLibraryPlugin()
    monkeypatch.setattr(plugin, "get_default_path", AsyncMock(return_value=str(lib)))
    launch = AsyncMock()
    monkeypatch.setattr(
        "streamarr.modules.gaming.routes.coordinator.launch_session", launch
    )
    result = await plugin.handle_completed_download(
        download_context={"media_item": game, "release": row},
        files=[installer, other],
        db=db,
    )
    assert result["success"] and result["files_imported"] == 1
    imported = (await db.scalars(select(MediaFile))).one()
    assert imported.source_release_guid == row.guid
    if slug == "pc":
        assert imported.format == PC_PACKAGE
        assert imported.file_path == str(installer)
        assert not game.extra_data
    elif slug == "n64":
        assert imported.file_path == str(lib / "roms/n64" / game.title / installer.name)
    state = await check_availability(db, game, test_user.guid)
    assert state.status == ("available" if slug == "n64" else "setup_required")
    if slug != "n64":
        result = await client.post(
            f"/api/coordinator/launch/{game.guid}",
            headers=user_headers,
            json={"platform": slug},
        )
        assert result.status_code == 422
        launch.assert_not_awaited()


async def test_other_platform_is_not_mistaken_for_the_waiting_game(
    client, user_headers, db_session, catalog_game, tmp_path
):
    path = tmp_path / "local.nes"
    path.touch()
    db_session.add_all(
        [
            MediaFile(
                file_path=str(path),
                file_name=path.name,
                media_item_guid=catalog_game.guid,
            ),
            release(catalog_game, "N64"),
        ]
    )
    await db_session.commit()
    url = f"/api/media/{catalog_game.guid}/availability"
    assert (await client.get(url, headers=user_headers)).json()["status"] == "available"
    url += "?game_platform=n64"
    assert (await client.get(url, headers=user_headers)).json()[
        "status"
    ] == "downloadable"
    response = await client.post(
        f"/api/play/{catalog_game.guid}?game_platform=n64", headers=user_headers
    )
    assert response.json()["status"] == "downloading"
    assert (await client.get(url, headers=user_headers)).json()[
        "status"
    ] == "downloading"
    add_download.kiq.assert_awaited_once()


async def test_no_phantom_coordinator_download_or_store_on_empty_result(
    client,
    user_headers,
    catalog_game,
    monkeypatch,
):
    launch = AsyncMock()
    monkeypatch.setattr(
        "streamarr.modules.gaming.routes.coordinator.launch_session", launch
    )
    url = f"/api/coordinator/launch/{catalog_game.guid}"
    for expected in [425, 422]:
        r = await client.post(url, json={"platform": "n64"}, headers=user_headers)
        assert r.status_code == expected
    tasks.search_media_item_releases.kiq.assert_awaited_once()
    launch.assert_not_awaited()
    add_download.kiq.assert_not_awaited()


@pytest.mark.parametrize("slug", ["pc", "switch"])
async def test_download_only_offers_do_not_launch(
    db_session, catalog_game, client, user_headers, monkeypatch, slug
):
    db_session.add(release(catalog_game, slug))
    await db_session.commit()
    launch = AsyncMock()
    monkeypatch.setattr(
        "streamarr.modules.gaming.routes.coordinator.launch_session", launch
    )
    [option] = await cp.available_platforms(db_session, catalog_game)
    assert option["release_available"] and not option["can_launch"]
    response = await client.post(
        f"/api/play/{catalog_game.guid}?game_platform={slug}", headers=user_headers
    )
    assert response.json()["status"] == "downloading"
    assert (await db_session.scalar(select(Download))).title == "Star Meadow " + slug
    launch.assert_not_awaited()
    add_download.kiq.assert_awaited_once()


async def test_untagged_download_keeps_its_platform_for_retries(
    db_session, catalog_game, client, user_headers
):
    from streamarr.modules.downloads.services.download import DownloadService

    db_session.add(release(catalog_game, "(Europe)"))
    await db_session.commit()
    response = await client.post(
        f"/api/play/{catalog_game.guid}?game_platform=snes", headers=user_headers
    )
    assert response.json()["status"] == "downloading"
    download = await db_session.scalar(select(Download))
    catalog_game.platforms.append(Platform(name="Nintendo 64"))
    db_session.add(release(catalog_game, "N64"))
    await db_session.commit()
    assert await DownloadService(db_session).retry_parameters(download) == {
        "platform": "snes"
    }
    assert set(await game_releases(db_session, catalog_game.guid)) == {"n64", "snes"}
    mismatch = await client.post(
        f"/api/play/{catalog_game.guid}?game_platform=n64", headers=user_headers
    )
    assert mismatch.json()["status"] == "error"
    add_download.kiq.assert_awaited_once()


async def test_pc_category_supports_an_untagged_release_even_on_a_console_entry(
    db_session, catalog_game, monkeypatch
):
    db_session.add(
        Indexer(
            guid=uuid4(),
            label="Game catalog",
            type="newznab",
            host="https://example.invalid",
            api_key="fixture",
            categories=[
                IndexerCategory(
                    guid=uuid4(),
                    category_type="game",
                    label="Games",
                    newznab_category_id=4050,
                )
            ],
        )
    )
    await db_session.commit()
    request = AsyncMock(
        return_value={
            "channel": {
                "item": [
                    {
                        "title": "Star.Meadow",
                        "link": "https://example.invalid/game",
                        "newznab:attr": [
                            {"@attributes": {"name": "category", "value": "4050"}}
                        ],
                    },
                ]
            }
        }
    )
    monkeypatch.setattr(NabIndexer, "_request", request)
    await ReleaseSearchService(db_session).search_and_store_releases(
        str(catalog_game.guid)
    )
    assert set(await game_releases(db_session, catalog_game.guid)) == {"pc"}


async def test_personal_platform_scope_applies_to_picker_and_playback_download(
    db_session, catalog_game, client, user_headers, test_user
):
    db_session.add_all([release(catalog_game, "N64"), release(catalog_game, "SNES")])
    test_user.library_rules = {"games": {"platforms": ["snes"]}}
    await db_session.commit()
    game = catalog_game.guid
    response = await client.get(
        f"/api/coordinator/platforms/{game}", headers=user_headers
    )
    assert response.status_code == 200
    assert [o["platform"] for o in response.json()] == ["snes"]
    assert (
        await client.get(
            f"/api/media/{game}/availability?game_platform=n64", headers=user_headers
        )
    ).status_code == 422
    result = await client.post(
        f"/api/play/{game}?game_platform=n64", headers=user_headers
    )
    assert result.json()["status"] == "unavailable"
    assert await db_session.scalar(select(Download)) is None
    add_download.kiq.assert_not_awaited()


@pytest.mark.parametrize("unsafe", [False, True])
async def test_pc_package_notices_wait_for_approval_and_invalid_receipts_leave_no_files(
    db_session, catalog_game, tmp_path, monkeypatch, test_user, unsafe
):
    import json

    from streamarr.modules.acquisition.services import acquisition
    from streamarr.modules.downloads.models.downloads import DownloadStatus
    from streamarr.modules.downloads.services.download import DownloadService
    from streamarr.modules.gaming.models.installations import BuildReceipt, GameBuild
    from streamarr.modules.libraries.types.games import GameLibraryPlugin

    db, game = db_session, catalog_game
    monkeypatch.setenv(
        "DOWNLOADER_MOUNT_MAP", json.dumps({"usenet": ["/downloads", str(tmp_path)]})
    )
    folder = tmp_path / "package"
    folder.mkdir()
    (folder / "bin").mkdir()
    (folder / "bin" / "setup.exe").write_bytes(b"MZsetup")
    (folder / "part1.bin").write_bytes(b"fixture")
    (folder / "selective-de.bin").write_bytes(b"fixture")
    (folder / "unrelated.txt").write_text("outside receipt")
    files = ["bin/setup.exe", "part1.bin", "selective-de.bin"]
    if unsafe:
        (folder / "part2.bin").symlink_to(tmp_path / "outside")
        files.append("part2.bin")
    monkeypatch.setattr(
        GameLibraryPlugin,
        "get_default_path",
        AsyncMock(return_value=str(tmp_path / "games")),
    )
    monkeypatch.setattr(acquisition, "complete", AsyncMock())
    row = release(game, "PC GOG")
    row.release_metadata = {"platform": "pc"}
    task = Download(
        guid=uuid4(),
        external_id=uuid4().hex,
        title=row.title,
        type="usenet",
        downloader_id=await db.scalar(select(Downloader.guid)),
        media_release_link_guid=row.links[0].guid,
        status=DownloadStatus.COMPLETED,
        import_receipt={"path": str(folder), "files": files, "attempt": 1},
        user_guid=test_user.guid,
    )
    db.add_all([row, task])
    await db.commit()
    service = DownloadService(db)
    result = await service.handle_completed_download(
        task.external_id, str(folder), files
    )
    acquisition.complete.assert_not_awaited()
    if unsafe:
        assert not result["success"] and result["blacklisted"] is False
        assert task.status == DownloadStatus.FAILED
        assert not await db.scalar(select(MediaFile.guid))
        assert not await db.scalar(select(GameBuild.guid))
        assert not row.blacklisted_reason
        return
    assert result.get("setup_required"), result
    assert task.status == DownloadStatus.IMPORTED and task.import_receipt is None
    await service.handle_completed_download(task.external_id, str(folder), files)
    package = (await db.scalars(select(GameBuild))).one()
    receipt = (await db.scalars(select(BuildReceipt))).one()
    assert package.phase == "waiting" and str(package.guid) == result["installation"]
    assert {f["path"] for f in package.manifest["files"]} == set(files)
    assert receipt.build == package.guid and receipt.requester == test_user.guid
    assert not receipt.notified_at and (folder / "part1.bin").read_bytes() == b"fixture"
    assert (await db.scalars(select(MediaFile))).one().file_path == str(
        folder / "bin" / "setup.exe"
    )

    # A second request after admin selection must not install the same release twice.
    from streamarr.modules.gaming.services.installs import queue

    package.components = ["selective-de.bin"]
    package.edition = "Selected"
    package.fingerprint = queue.identity(
        game.guid,
        package.source,
        package.product,
        package.edition,
        package.release,
        package.components,
    )
    package.phase = "copying"
    await db.commit()
    again = Download(
        guid=uuid4(),
        external_id=uuid4().hex,
        title=row.title,
        type="usenet",
        downloader_id=task.downloader_id,
        media_release_link_guid=row.links[0].guid,
        status=DownloadStatus.COMPLETED,
        import_receipt={"path": str(folder), "files": files, "attempt": 1},
        user_guid=test_user.guid,
    )
    db.add(again)
    await db.commit()
    joined = await service.handle_completed_download(
        again.external_id, str(folder), files
    )
    assert joined["installation"] == result["installation"]
    assert (await db.scalars(select(GameBuild.guid))).one() == package.guid
    assert len(list(await db.scalars(select(BuildReceipt.download_guid)))) == 2
