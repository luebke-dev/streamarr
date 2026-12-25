"""Detect intros by audio fingerprint and closing credits from video transitions."""

import asyncio
import logging
import uuid
from collections import defaultdict
from heapq import nlargest
from itertools import accumulate, combinations, product
from statistics import median

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.computing.services.computing import (
    ComputingService,
)
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.playback.models.media_marker import MarkerSource, MarkerType
from streamarr.modules.playback.schemas.media_marker import MediaMarkerCreate
from streamarr.modules.playback.services.chapters import read_chapters
from streamarr.modules.playback.services.media_marker import (
    MediaMarkerService,
    missing_video_markers,
)
from streamarr.modules.playback.services.outro import detect_outro

logger = logging.getLogger(__name__)

INTRO_ANALYSIS_DURATION = 600  # First 10 minutes
MIN_CONFIDENCE = 0.7
MIN_ALIGNMENT_VOTES = 14


def _parse_fingerprints(fingerprints: dict[str, str]) -> dict[str, list[int]]:
    parsed = {}
    for guid, raw in fingerprints.items():
        line = next(
            (s for s in raw.splitlines() if s.startswith("FINGERPRINT=")), ""
        )
        try:
            values = [int(n) & 0xFFFFFFFF for n in line[12:].split(",")]
        except ValueError:
            continue
        if len(values) >= 80:
            parsed[guid] = values

    return parsed


def _fingerprint_indices(parsed):
    # Ignore repetitive hashes (silence) and vote for alignments using rare hashes.
    indices = {}
    for guid, values in parsed.items():
        index = defaultdict(list)
        for i, value in enumerate(values):
            for mask in (0x55555555, 0xAAAAAAAA):
                index[mask, value & mask].append(i)
        indices[guid] = {v: loc for v, loc in index.items() if len(loc) <= 4}

    return indices


def _dense_runs(left, right, x, y, length):
    """Match contiguous runs without rescanning the 20-sample window for every hash."""
    # Repeated constant hashes (notably silence) provide no new evidence.
    # Otherwise a short shared jingle followed by a quiet scene can look
    # like a full-length intro.
    hits = (
        (left[x + i] ^ right[y + i]).bit_count() <= 8
        and (i == 0 or left[x + i] != left[x + i - 1] or right[y + i] != right[y + i - 1])
        for i in range(length)
    )
    counts = list(accumulate(hits, initial=0))
    start = None
    for i in range(19, length + 1):
        if i < length and counts[i + 1] - counts[i - 19] >= 15:
            if start is None:
                start = i - 14
        elif start is not None:
            end = i - 5
            if end - start >= 80 and counts[end] - counts[start] >= 0.8 * (end - start):
                yield start, end
            start = None


def _candidate_offsets(left, right):
    # Keep the location of each vote. A strong match in one part of a recording
    # cannot establish that a different, silent run is also a shared theme.
    votes = defaultdict(list)
    for key in left.keys() & right.keys():
        for i, j in product(left[key], right[key]):
            votes[i - j].append(i)
    return nlargest(4, votes.items(), key=lambda pair: len(pair[1]))


def _align_fingerprints(parsed):
    indices = _fingerprint_indices(parsed)
    matches = defaultdict(list)
    for a, b in combinations(parsed, 2):
        left, right = indices[a], indices[b]
        for offset, anchors in _candidate_offsets(left, right):
            if len(anchors) < MIN_ALIGNMENT_VOTES:
                break
            x, y = max(offset, 0), max(-offset, 0)
            length = min(len(parsed[a]) - x, len(parsed[b]) - y)
            for start, end in _dense_runs(parsed[a], parsed[b], x, y, length):
                if sum(x + start <= i < x + end for i in anchors) < MIN_ALIGNMENT_VOTES:
                    continue
                matches[a].append((start + x, end + x, b))
                matches[b].append((start + y, end + y, a))
    return matches


class ChromaprintService:
    """Audio fingerprint extraction and comparison for intro/outro detection."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def extract_and_store_fingerprint(
        self, media_file_guid: uuid.UUID
    ) -> str | None:
        """
        Extract chromaprint fingerprint for a media file and store it in the DB.

        Returns the raw fingerprint string, or None on failure.
        """
        file = await self.db.get(MediaFile, media_file_guid)
        if not file:
            return None

        async with ComputingService(self.db) as computing:
            fp = await self._extract_fingerprint(
                computing, file.file_path, INTRO_ANALYSIS_DURATION
            )

        if fp:
            file.chromaprint_raw = fp
            await self.db.commit()
            logger.info("Stored chromaprint for file %s", media_file_guid)

        return fp

    async def detect_intros_for_season(
        self, season_guid: uuid.UUID, *, include_outros: bool = True, target: uuid.UUID | None = None
    ) -> dict:
        """
        Detect intros (chromaprint) and outros (chapters and black frames) for all
        episodes in a season.
        """
        # Get all episodes for this season with their files
        episodes_result = await self.db.execute(
            select(MediaItem)
            .where(MediaItem.parent_guid == season_guid)
            .options(selectinload(MediaItem.files))
            .order_by(MediaItem.sequence_number)
        )
        episodes = episodes_result.scalars().all()

        marker_service = MediaMarkerService(self.db)
        need_intro = True
        if target is not None:
            current = next((ep for ep in episodes if ep.guid == target and ep.files), None)
            if current is None:
                return {"detected": 0, "skipped": "missing_episode"}
            missing = missing_video_markers(
                await marker_service.get_effective_markers(target), episode=True
            )
            need_intro = MarkerType.INTRO in missing
            include_outros = include_outros and MarkerType.OUTRO in missing
            # A playback request must not launch a full season scan. Reuse nearby
            # cached audio signatures and only write markers for this episode.
            peers = [ep for ep in episodes if ep.guid != target and ep.files]
            peers.sort(key=lambda ep: abs((ep.sequence_number or 0) - (current.sequence_number or 0)))
            episodes = [current, *peers[:2]]
        # Only the intro comparison requires another episode.
        if target is None and len(episodes) < (1 if include_outros else 2):
            logger.info(
                "Season %s has too few episodes for this analysis", season_guid
            )
            return {"detected": 0, "skipped": "too_few_episodes"}

        result = {}
        if need_intro and len(episodes) >= 2:
            intro = await self._intro_markers(episodes, target, marker_service)
            if intro:
                result["intro"] = intro
        if not include_outros:
            result["detected"] = result.get("intro", {}).get("detected", 0)
            return result
        outro_stored = await self._outro_markers(episodes, target, marker_service)
        if outro_stored:
            result["outro"] = {"detected": outro_stored}

        if not result:
            logger.info("No intro or outro found for season %s", season_guid)
            return {"detected": 0, "skipped": "no_common_segment"}

        total = sum(r.get("detected", 0) for r in result.values())
        result["detected"] = total
        return result


    async def _fingerprints(self, episodes):
        # Load cached fingerprints and extract missing ones
        fingerprints = {}
        need_extraction = []

        for ep in episodes:
            if not ep.files:
                continue
            file = ep.files[0]
            if file.chromaprint_raw:
                fingerprints[str(ep.guid)] = file.chromaprint_raw
            else:
                need_extraction.append((ep, file))

        # Extract missing fingerprints
        if need_extraction:
            async with ComputingService(self.db) as computing:
                for ep, file in need_extraction:
                    try:
                        fp = await self._extract_fingerprint(
                            computing, file.file_path, INTRO_ANALYSIS_DURATION
                        )
                        if fp:
                            fingerprints[str(ep.guid)] = fp
                            file.chromaprint_raw = fp
                    except Exception as e:
                        logger.warning(
                            "Failed to extract fingerprint for %s: %s", ep.guid, e
                        )

            await self.db.commit()
        return fingerprints

    async def _intro_markers(self, episodes, target, marker_service):
        fingerprints = await self._fingerprints(episodes)
        if len(fingerprints) < 2:
            return None
        by_episode = await asyncio.to_thread(
            self._find_common_segments, fingerprints
        )
        if target is not None:
            by_episode = {k: v for k, v in by_episode.items() if k == str(target)}
        for guid, segments in by_episode.items():
            # One intro per detector and episode. Prefer the strongest agreement
            # across peers, then the earliest section. Never skip the story
            # between two recurring sections.
            start, end, confidence = max(segments, key=lambda row: (row[2], -row[0]))
            await marker_service.create_marker(
                uuid.UUID(guid),
                MediaMarkerCreate(
                    marker_type=MarkerType.INTRO,
                    start_seconds=start,
                    end_seconds=end,
                    source=MarkerSource.CHROMAPRINT,
                    confidence=confidence,
                ),
            )
        if by_episode:
            return {"detected": len(by_episode), "segments": len(by_episode)}
        return None

    async def _outro_markers(self, episodes, target, marker_service) -> int:
        outro_stored = 0
        async with ComputingService(self.db) as computing:
            for ep in episodes:
                if target is not None and ep.guid != target:
                    continue
                if not ep.files:
                    continue
                file = ep.files[0]
                if not file.duration:
                    continue
                try:
                    outro = await detect_outro(
                        computing,
                        file.file_path,
                        file.duration,
                        episode_chapters=read_chapters(ep, probe_data=file.probe_data),
                    )
                    if outro is not None:
                        await marker_service.create_marker(
                            ep.guid,
                            MediaMarkerCreate(
                                marker_type=MarkerType.OUTRO,
                                start_seconds=round(outro.start, 3),
                                end_seconds=outro.end,
                                source=MarkerSource.SILENCE,
                                confidence=0.8,
                            ),
                        )
                        outro_stored += 1
                        logger.info(
                            "Detected outro for %s at %.1fs",
                            ep.title,
                            outro.start,
                        )
                except Exception as e:
                    logger.warning("Outro detection failed for %s: %s", ep.guid, e)

        return outro_stored

    async def detect_credits_for_movie(self, media_item_guid: uuid.UUID) -> dict | None:
        """Detect movie credits from the closing black frame sequence."""
        result = await self.db.execute(
            select(MediaItem)
            .where(MediaItem.guid == media_item_guid)
            .options(selectinload(MediaItem.files))
        )
        media_item = result.scalar_one_or_none()
        if not media_item or not media_item.files:
            return None

        file = media_item.files[0]
        if not file.duration:
            return None

        async with ComputingService(self.db) as computing:
            credits = await detect_outro(
                computing, file.file_path, file.duration
            )

        if credits is None:
            return {"detected": False}

        marker_service = MediaMarkerService(self.db)
        await marker_service.create_marker(
            media_item_guid,
            MediaMarkerCreate(
                marker_type=MarkerType.CREDITS,
                start_seconds=credits.start,
                end_seconds=credits.end,
                source=MarkerSource.SILENCE,
                confidence=0.8,
            ),
        )

        return {"detected": True, "credits_start": credits.start}

    async def _extract_fingerprint(
        self, computing: ComputingService, file_path: str, duration: float
    ) -> str | None:
        """Return the raw fingerprint from a bounded analysis job."""
        output = await computing.analyze(
            file_path, "fingerprint", duration=max(1, int(duration))
        )
        return next(
            (
                line
                for line in output.decode(errors="replace").splitlines()
                if line.startswith("FINGERPRINT=") and line[12:].strip()
            ),
            None,
        )

    @staticmethod
    def _find_common_segments(
        fingerprints: dict[str, str],
    ) -> dict[str, list[tuple[float, float, float]]]:
        """Match recurring audio on each episode's own timeline."""
        parsed = _parse_fingerprints(fingerprints)
        matches = _align_fingerprints(parsed)
        # Chromaprint advances 1365 samples at 11025 Hz per item.
        step = 1365 / 11025
        result = {}
        for guid, ranges in matches.items():
            segments = []
            for start, end, _ in sorted(ranges):
                peers = {
                    other: (s, e)
                    for s, e, other in ranges
                    if abs(s - start) <= 32 and abs(e - end) <= 32
                }
                confidence = len(peers) / (len(parsed) - 1)
                if confidence < MIN_CONFIDENCE:
                    continue
                begin = round(median(s for s, _ in peers.values()) * step, 1)
                finish = round(median(e for _, e in peers.values()) * step, 1)
                if not segments or begin >= segments[-1][1]:
                    segments.append((begin, finish, confidence))
            if segments:
                result[guid] = segments
        return result
