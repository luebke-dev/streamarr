"""An opaque basename is not sufficient evidence for a movie or episode."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from streamarr.modules.downloads.models.downloads import DownloadStatus
from streamarr.modules.downloads.routes import webhooks
from streamarr.modules.downloads.services import import_files
from streamarr.modules.downloads.services.dispatch import reserve_download
from streamarr.modules.downloads.services.download import DownloadService
from streamarr.modules.downloads.services.import_delivery import defer_import
from streamarr.modules.downloads.services.importer import DownloadImporter
from streamarr.modules.downloads.services.video_source import matches_video
from streamarr.modules.media.models.media import MediaItem, MediaType
from tests.downloads.test_release_sources import candidate, duplicates

STEM = "0123456789abcdef" * 2
TITLE = "Example.Series.S02E04.2160p.WEB-DL"


@pytest.mark.parametrize(
    ("title", "ok"),
    [
        ("Example.Movie.2025.1080p", True),
        ("Original.Title.2025.1080p", True),
        ("Example.Unrelated.Movie.2025.1080p", False),
        ("Example.Movie.2024.1080p", False),
        ("Example.Movie.2160p", False),
        ("Example.Movie.2025.S01E01", False),
    ],
)
def test_movie_identity_includes_known_year_and_alternate_title(title, ok):
    item = MediaItem(
        title="Example Movie",
        original_title="Original Title",
        release_date=datetime(2025, 1, 1),
        media_type=MediaType.MOVIES,
    )
    assert matches_video(title, item.title, item) is ok


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "deferred",
        "no_evidence",
        "wrong_size",
        "wrong_title",
        "wrong_stem",
        "wrong_job",
        "other_service",
        "additional_file",
        "wrong_folder",
        "wrong_season",
        "wrong_episode",
        "different_show",
        "multiple_episodes",
        "invalid_size",
        "missing_episode",
        "invalid_metadata",
        "named_conflict",
        "repeated_episodes",
        "mixed_numbering",
        "remapped",
        "link",
        "invalid_source",
    ],
)
async def test_file_identity_survives_only_its_own_receipt(
    db_session, tmp_path, monkeypatch, case
):
    db = db_session
    target, item, first, alias = await duplicates(db)
    item.parent = MediaItem(
        title="Season 2",
        media_type=MediaType.SEASONS,
        sequence_number=2,
        parent=MediaItem(title="Example Series", media_type=MediaType.SHOWS),
    )
    item.sequence_number = 4
    if case == "remapped":
        item.parent.parent.extra_data = {"monitoring": {"mapping": {"2x4": [2, 5]}}}
    first.release.title = {
        "wrong_season": "Example.Series.S01E04.1080p",
        "wrong_episode": "Example.Series.S02E05.1080p",
        "different_show": "Example.Other.S02E04.1080p",
        "multiple_episodes": "Example.Series.S02E04-E06.1080p",
        "missing_episode": "Example.Series.2160p",
        "repeated_episodes": "Example.Series.S02E04.S02E05.1080p",
        "mixed_numbering": "Example.Series.S02E04.2x05.1080p",
        "invalid_source": "Example.Series.S02E04/other",
    }.get(case, TITLE)
    job = candidate(target, first)
    job.external_id = str(job.guid)
    job.status = DownloadStatus.DOWNLOADING
    db.add(job)
    await db.commit()
    folder = tmp_path / "out"
    folder.mkdir()
    video = folder / (STEM + ".mkv" if case != "named_conflict" else "Other.S03E08.mkv")
    video.write_bytes(b"synthetic file")
    files = [video.name]
    metadata = {"title": first.release.title, "size": video.stat().st_size}
    if case == "wrong_title":
        metadata["title"] += "-different"
    if case == "wrong_size":
        metadata["size"] += 1
    if case == "invalid_size":
        metadata["size"] = True
    if case == "additional_file":
        files.append("other.mkv")
    payload = {
        "id": job.external_id,
        "path": str(folder),
        "files": files,
        "archive": metadata,
    }
    if case == "no_evidence":
        del payload["archive"]
    elif case == "invalid_metadata":
        payload["archive"] = ["unexpected"]
    elif case == "wrong_job":
        payload["id"] = "different"
    task = SimpleNamespace(kiq=AsyncMock())
    monkeypatch.setattr(webhooks, "worker_task", lambda _: task)
    monkeypatch.setattr(
        webhooks, "is_within_allowed_roots", lambda path: path == str(folder)
    )
    transport = "torrent" if case == "other_service" else "usenet"
    assert (await webhooks._queue_import(db, job, transport, payload))["processed"]
    task.kiq.assert_awaited_once()
    service = DownloadImporter(DownloadService(db))
    plugin = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(service, "_run_import_plugin", plugin)
    if case == "deferred":
        await defer_import(db, job, str(folder), files)
        job.import_receipt = {**job.import_receipt, "waiting": False}
        await db.commit()
    if case == "wrong_stem":
        video = video.rename(folder / ("f" * 32 + ".mkv"))
    elif case == "link":
        original = video.rename(tmp_path / "outside")
        video.symlink_to(original)
    elif case == "wrong_folder":
        video = video.rename(tmp_path / video.name)
    result = await service._import_completed(
        job, first.release, item, [video], video.parent
    )
    if case in {"valid", "deferred"}:
        assert result["success"]
        plugin.assert_awaited_once_with(
            job, first.release, item, [video], {item: video}
        )
        assert not first.blacklisted_reason
    else:
        assert not result["success"] and not result["blacklisted"]
        assert job.status == DownloadStatus.FAILED and first.blacklisted_reason
        assert first.release.blacklisted_reason is None
        assert await reserve_download(db, candidate(target, alias)) is None
        plugin.assert_not_called()
    assert video.read_bytes() == b"synthetic file"


@pytest.mark.parametrize("kind", [MediaType.MOVIES, MediaType.EPISODES])
async def test_named_video_in_an_archive_directory_needs_its_own_receipt(
    kind, tmp_path, monkeypatch
):
    monkeypatch.setattr(import_files, "MOUNT_RETRY_DELAYS", (0,))
    folder = tmp_path / "inbox"
    video = folder / "Disc 1" / "Feature.mkv"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"fixture")
    other = tmp_path / "unrelated.mkv"
    other.write_bytes(b"unrelated")
    (video.parent / "Extra.mkv").write_bytes(b"extra")
    (video.parent / "Link.mkv").symlink_to(other)
    (folder / "Alias").symlink_to(video.parent, target_is_directory=True)
    (folder / "Foreign").symlink_to(tmp_path, target_is_directory=True)
    assert await import_files.completed_files(folder, kind, []) == []
    receipt = [
        "Disc 1/Feature.mkv",
        "Disc 1/Feature.mkv",
        "Disc 1/Link.mkv",
        "Alias/Feature.mkv",
        "Foreign/unrelated.mkv",
        "../unrelated.mkv",
        str(other),
        str(video),
    ]
    assert await import_files.completed_files(folder, kind, receipt) == [video]
    assert await import_files.completed_files(folder, kind, receipt[2:]) == []
