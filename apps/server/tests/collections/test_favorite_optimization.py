"""Only synthetic media and isolated DB rows. Never contact an indexer or real host."""

import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import select

from streamarr.modules.acquisition.models.media_watch import ArchivedFile
from streamarr.modules.libraries.schemas.library import (
    FavoriteOptimizationPolicy as Policy,
)
from streamarr.modules.libraries.services.library import LibraryConfigService
from streamarr.modules.libraries.services.video_import import restore
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.storage.services import favorite_optimization as worker
from streamarr.modules.storage.services import optimization_archive as archive
from streamarr.modules.storage.services import optimization_files as files
from streamarr.modules.storage.services import optimization_jobs as jobs
from streamarr.modules.storage.services import optimization_plan as plan

from .test_file_retention import _favorite, _source


def _track(kind, name, language="eng", **flags):
    return {
        "codec_type": kind,
        "codec_name": name,
        "tags": {"language": language},
        "disposition": flags,
    }


def _before():
    return {
        "streams": [
            {
                **_track("video", "h264"),
                "width": 1920,
                "height": 1080,
                "pix_fmt": "yuv420p",
            },
            _track("audio", "aac", "ger"),
            _track("audio", "aac"),
            _track("subtitle", "subrip", "eng"),
            _track("subtitle", "subrip", "deu"),
        ],
        "format": {"duration": "120.000", "size": "7"},
        "chapters": [
            {"start_time": "1.0", "end_time": "67.0", "tags": {"title": "First"}}
        ],
    }


def _policy(**update):
    return Policy(
        **{
            "enabled": True,
            "audio_languages": ["de"],
            "subtitle_mode": "languages",
            "subtitle_languages": ["de"],
            **update,
        }
    )


def _after():
    probe = _before()
    probe["streams"][0]["codec_name"] = "hevc"
    probe["format"]["size"] = "4"
    del probe["streams"][3]
    del probe["streams"][2]
    return probe


@pytest.mark.parametrize(
    "bad",
    [
        {"minimum_savings": 0},
        {"minimum_savings": 91},
        {"restore_days": 0},
        {"restore_days": 366},
        {"enabled": "true"},
        {"video_codec": "unknown"},
        {"audio_languages": ["und"]},
        {"subtitle_mode": "delete"},
        {"upgrade_optimized": 1},
        {"extra": True},
    ],
)
def test_strict_settings(bad):
    with pytest.raises(ValidationError):
        Policy(**bad)


def test_opt_in_and_track_selections_are_independent():
    probe = _before()
    assert not Policy().upgrade_optimized
    assert plan.plan("a.mkv", probe, Policy()) is None
    assert plan.plan("a.avi", probe, _policy()) is None
    assert plan.plan("a.mkv", probe, Policy(enabled=True, video_codec="keep")) is None
    spec = plan.plan("a.mkv", probe, _policy())
    assert spec["video_codec"] == "hevc" and spec["resolution"] is None
    assert spec["remove_audio"] == [1] and spec["remove_subtitles"] == [0]
    assert plan.enough_space_saved(spec, 100, 85)
    assert not plan.enough_space_saved(spec, 100, 86)
    assert not plan.enough_space_saved(plan.remux_only(spec), 100, 100)
    assert plan.enough_space_saved(plan.remux_only(spec), 100, 99)
    spec = plan.plan(
        "a.mp4",
        probe,
        _policy(audio_languages=["fr"], subtitle_mode="none", video_codec="keep"),
    )
    assert (
        not spec["remove_audio"]
        and spec["remove_subtitles"] == [0, 1]
        and spec["video_codec"] == "copy"
    )
    assert not plan.remux_only(spec)


def test_sensitive_tracks_and_hdr_stay_intact():
    probe = _before()
    probe["streams"][0]["color_transfer"] = "smpte2084"
    probe["streams"] += [
        _track("audio", "ac3", "und"),
        _track("audio", "ac3", "ita", visual_impaired=1),
        _track("subtitle", "subrip", "und"),
        _track("subtitle", "subrip", "ita", forced=1),
    ]
    spec = plan.plan("a.mkv", probe, _policy(max_resolution="720p"))
    assert spec["video_codec"] == "copy" and spec["resolution"] is None
    assert spec["remove_audio"] == [1] and spec["remove_subtitles"] == [0]
    probe["streams"][0].pop("color_transfer")
    assert (
        plan.plan("a.mkv", probe, _policy(max_resolution="720p"))["resolution"]
        == "1280x720"
    )


def test_reject_silent_content_changes():
    spec = plan.plan("a.mkv", _before(), _policy())
    plan.verify(_before(), _after(), spec, 7, 4)
    for section, key, value in [
        ("format", "duration", "10"),
        ("format", "size", "5"),
        (0, "width", 1600),
        (0, "codec_name", "vp9"),
        (1, "tags", {"language": "it"}),
        (2, "codec_name", "other"),
    ]:
        result = _after()
        (result["streams"][section] if isinstance(section, int) else result[section])[
            key
        ] = value
        with pytest.raises(ValueError):
            plan.verify(_before(), result, spec, 7, 4)
    result = _after()
    result["chapters"] = []
    with pytest.raises(ValueError, match="Chapters"):
        plan.verify(_before(), result, spec, 7, 4)


def test_later_direct_release_must_be_enabled_meet_target_and_not_downgrade():
    file = SimpleNamespace(
        height=1080,
        source_release_guid=uuid4(),
        optimization={"state": "optimized", "transcoded": True},
    )
    release = SimpleNamespace(
        title="Feature.1080p.WEB-DL.x265",
        quality=None,
        guid=uuid4(),
        release_metadata={"languages": ["de"]},
    )
    policy = _policy(upgrade_optimized=True)
    assert plan.direct_upgrade(file, release, policy)
    assert not plan.direct_upgrade(file, release, _policy())
    for key, value in [
        ("enabled", False),
        ("video_codec", "keep"),
        ("video_codec", "av1"),
        ("max_resolution", "720p"),
        ("audio_languages", ["de", "en"]),
    ]:
        assert not plan.direct_upgrade(
            file, release, policy.model_copy(update={key: value})
        )
    for key, value in [
        ("title", "Feature.720p.HEVC"),
        ("title", "Feature.1080p.x264"),
        ("title", "Feature.HEVC"),
        ("guid", file.source_release_guid),
    ]:
        change = deepcopy(release)
        setattr(change, key, value)
        assert not plan.direct_upgrade(file, change, policy)


async def _write(db, policy, category="movies"):
    await LibraryConfigService(db).write_type_settings(
        "plugin." + category, {"favorite_optimization": policy.model_dump()}
    )


@pytest_asyncio.fixture
async def qa(tmp_path, db_session, test_user, monkeypatch):
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.setattr(files, "TEMP", folder)
    monkeypatch.setattr(worker, "probe_local_file", AsyncMock(return_value=_before()))
    monkeypatch.setattr(archive, "media_in_use", AsyncMock(return_value=False))
    dispatch = AsyncMock(return_value="coordinator:default:" + uuid4().hex)
    monkeypatch.setattr(jobs.ComputingService, "start_optimization", dispatch)

    async def completed(*_args, **_kwargs):
        return {
            "status": "completed",
            "labels": {"optimization.session_id": dispatch.await_args.args[1]},
        }

    monkeypatch.setattr(jobs, "job_request", completed)
    return SimpleNamespace(
        db=db_session,
        user=test_user,
        folder=folder,
        root=tmp_path / "movies",
        dispatch=dispatch,
    )


async def _start(qa, source=None, policy=None):
    if not source:
        source = await _source(qa.db, qa.root)
    await _write(qa.db, policy or _policy())
    await _favorite(qa.db, qa.user, source, True)
    result = await worker.tick(qa.db)
    assert result["result"] == "running", result
    qa.source = source
    return source


def _report(qa, report=None):
    task = qa.dispatch.await_args.args
    destination = files.output(task[1].removeprefix("opt-"), task[2]["container"])
    destination.write_bytes(b"file")
    Path(str(destination) + ".json").write_text(json.dumps(report or _after()))


async def _saved(qa):
    source = await _start(qa)
    _report(qa)
    assert (await worker.tick(qa.db))["result"] == "optimized"
    assert source.path.read_bytes() == b"file"
    item = await qa.db.get(MediaFile, source.file, populate_existing=True)
    assert (
        item.codec == "hevc"
        and item.file_size == 4
        and item.chromaprint_raw == "fingerprint"
    )
    assert item.optimization["saved_bytes"] == 3
    backup = await qa.db.scalar(
        select(ArchivedFile)
        .filter_by(media_item_guid=source.item)
        .execution_options(populate_existing=True)
    )
    assert (
        backup and await asyncio.to_thread(Path(backup.stored).read_bytes) == b"fixture"
    )
    assert (
        timedelta(days=13)
        < backup.restore_until.replace(tzinfo=UTC) - datetime.now(UTC)
        <= timedelta(days=14)
    )
    assert not list(qa.folder.iterdir())
    return backup


@pytest.mark.asyncio
async def test_default_off_existing_manual_favorite_then_undo(qa, test_superuser):
    from streamarr.modules.acquisition.file_history import history

    source = await _source(qa.db, qa.root)
    await _favorite(qa.db, qa.user, source, True)
    assert (await worker.tick(qa.db))["checked"] == 0
    sidecar = source.path.with_suffix(".srt")
    sidecar.write_bytes(b"subtitles")
    await _start(qa, source)
    _report(qa)
    assert (await worker.tick(qa.db))["result"] == "optimized"
    await _write(qa.db, Policy())
    entry = await qa.db.scalar(
        select(ArchivedFile).filter_by(media_item_guid=source.item)
    )
    copies = await history(
        qa.db, test_superuser, source.item, restorable=True, page=1, per_page=20
    )
    assert copies.total == copies.restorable == 1
    assert copies.items[0].guid == entry.guid
    assert copies.items[0].saved_bytes == 3 and copies.items[0].restore_until
    await restore(qa.db, entry)
    events = await history(
        qa.db, test_superuser, source.item, restorable=False, page=1, per_page=20
    )
    assert events.restorable == 0
    assert [row.event for row in events.items] == ["restore", "optimize"]
    assert events.items[1].saved_bytes == 3
    assert events.items[1].name == source.path.name
    await _write(qa.db, _policy())
    assert (await worker.tick(qa.db))["checked"] == 0
    assert (
        source.path.read_bytes() == b"fixture" and sidecar.read_bytes() == b"subtitles"
    )
    original = await qa.db.get(MediaFile, source.file, populate_existing=True)
    assert original.optimization["state"] == "restored" and original.file_size == 7
    assert await qa.db.get(ArchivedFile, entry.guid) is None


@pytest.mark.asyncio
async def test_minimum_savings_falls_back_to_copy_for_audio_and_subtitles(qa):
    source = await _start(qa, policy=_policy(minimum_savings=90))
    _report(qa, {"skipped": "low_savings", "estimated_percent": 1})
    assert (await worker.tick(qa.db))["result"] == "running"
    second = qa.dispatch.await_args.args[2]
    assert (
        second["video_codec"] == "copy"
        and second["remove_audio"] == [1]
        and second["remove_subtitles"] == [0]
    )
    copy = _after()
    copy["streams"][0]["codec_name"] = "h264"
    _report(qa, copy)
    assert (await worker.tick(qa.db))["result"] == "optimized"
    assert source.path.read_bytes() == b"file"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    ["disable", "remove", "replace", "failed", "active", "damaged", "duplicate"],
)
async def test_no_swap_if_policy_or_source_changes(qa, monkeypatch, change):
    source = await _start(qa)
    _report(qa)
    if change == "disable":
        await _write(qa.db, Policy())
    if change == "remove":
        await _favorite(qa.db, qa.user, source, False)
    if change == "replace":
        source.path.write_bytes(b"differs")
    if change == "active":
        monkeypatch.setattr(archive, "media_in_use", AsyncMock(return_value=True))
    if change == "duplicate":
        await _source(qa.db, qa.root, library=source.library)
    if change == "damaged":
        _report(qa, {"format": {"size": "4", "duration": "22"}})
    if change == "failed":
        monkeypatch.setattr(
            jobs,
            "job_request",
            AsyncMock(
                return_value={
                    "status": "failed",
                    "labels": {
                        "optimization.session_id": qa.dispatch.await_args.args[1]
                    },
                }
            ),
        )
    await worker.tick(qa.db)
    assert source.path.read_bytes() == (
        b"differs" if change == "replace" else b"fixture"
    )
    assert not list(source.path.parent.glob("*.trash"))
    assert not list(qa.folder.iterdir())


@pytest.mark.asyncio
async def test_series_favorite_reaches_new_episodes(qa):
    show = await _source(qa.db, qa.root, MediaType.SHOWS, "series.txt")
    await _favorite(qa.db, qa.user, show, True)
    await _write(qa.db, _policy(), "shows")
    ep = await _source(
        qa.db,
        qa.root,
        MediaType.EPISODES,
        "part.mkv",
        library=show.library,
        parent=show.item,
    )
    assert (await worker.tick(qa.db))["result"] == "running"
    assert qa.dispatch.await_args.args[0] == str(ep.path)


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["active", "backup", "disabled", "none"])
async def test_expiry_only_removes_matching_backup(qa, changed):
    entry = await _saved(qa)
    saved = Path(entry.stored)
    entry.restore_until = datetime.now(UTC) - timedelta(minutes=1)
    await qa.db.commit()
    if changed == "active":
        qa.source.path.write_bytes(b"other")
    if changed == "backup":
        await asyncio.to_thread(saved.write_bytes, b"other")
    if changed == "disabled":
        await _write(qa.db, Policy())
    await worker.tick(qa.db)
    assert await asyncio.to_thread(saved.exists) == (changed != "none")
    assert qa.source.path.exists()


@pytest.mark.asyncio
async def test_restart_after_exchange_preserves_rollback(qa, monkeypatch):
    source = await _start(qa)
    _report(qa)
    original = files.exchange

    def interrupt(*args):
        original(*args)
        raise OSError("lost connection")

    monkeypatch.setattr(files, "exchange", interrupt)
    assert (await worker.tick(qa.db))["result"] == "recovery"
    assert source.path.read_bytes() == b"file"
    monkeypatch.setattr(files, "exchange", original)
    await worker.tick(qa.db)
    backup = await qa.db.scalar(
        select(ArchivedFile).filter_by(media_item_guid=source.item)
    )
    assert backup.optimization["state"] == "ready"
    await restore(qa.db, backup)
    assert source.path.read_bytes() == b"fixture"


def _candidate(item, title="Example.German.1080p.WEB-DL.x265"):
    return MediaRelease(
        guid=uuid4(),
        media_item_guid=item.guid,
        title=title,
        release_metadata={
            "languages": ["de"],
            "resolution": "720p" if "720p" in title else "1080p",
            "source": "webdl",
        },
    )


async def test_existing_optimized_copy_only_accepts_opted_in_direct_release(qa):
    await _saved(qa)
    item = await qa.db.get(MediaItem, qa.source.item)
    direct = _candidate(item)
    lower = _candidate(item, "Example.German.720p.WEB-DL.x265")
    other = _candidate(item, "Example.German.1080p.WEB-DL.x264")
    quality = worker.QualityProfileService(qa.db)
    auto = worker.AutoDownloadService(qa.db)
    original = await quality.best_existing_file(item.guid)
    qa.db.add(other)
    await qa.db.flush()
    original.source_release_guid = other.guid
    await qa.db.commit()
    assert await quality.cutoff_met(item)
    assert not await quality.is_upgrade_wanted(item, direct)
    assert not await auto._upgrade_candidates(
        item, qa.source.file, [direct, lower, other]
    )
    await _write(qa.db, _policy(upgrade_optimized=True))
    assert not await quality.cutoff_met(item)
    assert await quality.is_upgrade_wanted(item, direct)
    assert not await quality.is_upgrade_wanted(item, lower)
    assert not await quality.is_upgrade_wanted(item, other)
    assert await auto._upgrade_candidates(
        item, qa.source.file, [lower, other, direct]
    ) == [direct]
    qa.db.add(direct)
    await qa.db.flush()
    original.source_release_guid = direct.guid
    await qa.db.commit()
    assert not await quality.is_upgrade_wanted(item, direct)
    await _write(qa.db, _policy(enabled=False, upgrade_optimized=True))
    assert await quality.cutoff_met(item)


@pytest.mark.parametrize("rate", ["25/1", "0/0", "bogus"])
def test_variable_or_broken_rates_allow_only_lossless_track_edits(rate):
    probe = _before()
    probe["streams"][0].update(avg_frame_rate="24000/1001", r_frame_rate=rate)
    opts = plan.plan("video.mkv", probe, _policy())
    assert opts["video_codec"] == "copy"
    assert opts["remove_audio"] == [1]
    assert opts["remove_subtitles"] == [0]


async def test_lossless_cleanup_possible_on_host_without_target_encoder(qa):
    qa.dispatch.side_effect = [
        jobs.TranscodingDisallowedError(),
        "coordinator:default:" + uuid4().hex,
    ]
    await _start(qa)
    assert qa.dispatch.await_count == 2
    params = qa.dispatch.await_args.args[2]
    assert params["video_codec"] == "copy"
    assert params["remove_audio"] == [1] and params["remove_subtitles"] == [0]
    data = _after()
    data["streams"][0]["codec_name"] = "h264"
    _report(qa, data)
    assert (await worker.tick(qa.db))["result"] == "optimized"
    file = await qa.db.get(MediaFile, qa.source.file, populate_existing=True)
    assert not file.optimization["transcoded"]


async def test_policy_change_wakes_skipped_favorites_only(qa):
    source = await _source(qa.db, qa.root)
    await _favorite(qa.db, qa.user, source, True)
    await _write(qa.db, Policy(enabled=True, video_codec="keep"))
    assert (await worker.tick(qa.db))["result"] == "idle"
    current = await qa.db.get(MediaFile, source.file, populate_existing=True)
    assert current.optimization_due_at and current.optimization["reason"] == "unchanged"
    await _write(qa.db, _policy())
    assert (await worker.tick(qa.db))["result"] == "running"


@pytest.mark.parametrize(
    "scenario",
    ["restore_source", "restore_optimized", "expiry", "tampered", "disabled"],
)
async def test_direct_upgrade_during_grace_preserves_recovery(qa, scenario):
    from streamarr.modules.libraries.services.video_import import (
        archive as move_upgrade,
    )

    original = await _saved(qa)
    source = qa.source
    file = await qa.db.get(MediaFile, source.file, populate_existing=True)
    original_path = Path(original.stored)
    assert await move_upgrade(qa.db, file)
    upgraded = await qa.db.scalar(
        select(ArchivedFile).where(
            ArchivedFile.media_item_guid == source.item,
            ArchivedFile.guid != original.guid,
        )
    )
    assert upgraded and original.optimization["state"] == "superseded"
    optimized_path = Path(upgraded.stored)
    assert (
        await asyncio.to_thread(optimized_path.read_bytes) == b"file"
        and await asyncio.to_thread(original_path.read_bytes) == b"fixture"
    )
    if scenario == "restore_source":
        await restore(qa.db, original)
        assert (
            source.path.read_bytes() == b"fixture"
            and await asyncio.to_thread(optimized_path.read_bytes) == b"file"
        )
        assert not await asyncio.to_thread(original_path.exists)
    elif scenario == "restore_optimized":
        await restore(qa.db, upgraded)
        assert (
            source.path.read_bytes() == b"file"
            and original.optimization["state"] == "ready"
        )
        await restore(qa.db, original)
        assert source.path.read_bytes() == b"fixture"
    else:
        original.restore_until = datetime.now(UTC) - timedelta(seconds=30)
        await qa.db.commit()
        if scenario == "tampered":
            await asyncio.to_thread(optimized_path.write_bytes, b"other")
        if scenario == "disabled":
            await _write(qa.db, Policy())
        await worker.tick(qa.db)
        assert await asyncio.to_thread(original_path.exists) == (scenario != "expiry")
        assert await asyncio.to_thread(optimized_path.exists)


@pytest.mark.parametrize("direct", ["yes", "unavailable", "unwanted", "removed"])
async def test_use_existing_release_workflow_before_encoding(qa, monkeypatch, direct):
    source = await _source(qa.db, qa.root)
    await _write(qa.db, _policy())
    await _favorite(qa.db, qa.user, source, True)
    item = await qa.db.get(MediaItem, source.item)
    svc = worker.AutoDownloadService
    monkeypatch.setattr(worker.SettingsService, "get", AsyncMock(return_value=True))
    monkeypatch.setattr(
        svc, "_is_eligible", AsyncMock(return_value=direct != "unwanted")
    )
    candidate = SimpleNamespace(release=_candidate(item))

    async def lookup(*_args):
        if direct == "removed":
            await _favorite(qa.db, qa.user, source, False)
        return None if direct == "unavailable" else candidate

    monkeypatch.setattr(svc, "plan_release", lookup)
    submit = AsyncMock(return_value=True)
    monkeypatch.setattr(svc, "queue_plan", submit)
    result = await worker.tick(qa.db)
    if direct == "yes":
        submit.assert_awaited_once_with(
            candidate, None, upgrade=True, replace_media_file_guid=str(source.file)
        )
        assert result["result"] == "download"
        qa.dispatch.assert_not_called()
    elif direct == "removed":
        submit.assert_not_called()
        qa.dispatch.assert_not_called()
    else:
        assert result["result"] == "running"
        submit.assert_not_called()
