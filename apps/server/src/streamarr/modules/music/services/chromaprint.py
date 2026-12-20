"""Chromaprint-based audio fingerprinting for intro/outro detection."""

import asyncio
import logging
import os
import uuid
from collections import Counter, defaultdict
from itertools import accumulate, combinations
from statistics import median

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.computing.services.computing import (
    DEFAULT_FFMPEG_IMAGE,
    ComputingService,
)
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.playback.models.media_marker import MarkerSource, MarkerType
from streamarr.modules.playback.schemas.media_marker import MediaMarkerCreate
from streamarr.modules.playback.services.media_marker import MediaMarkerService

logger = logging.getLogger(__name__)

INTRO_ANALYSIS_DURATION = 600  # First 10 minutes
OUTRO_ANALYSIS_DURATION = 300  # Last 5 minutes
CREDITS_ANALYSIS_DURATION = 900  # Last 15 minutes
MIN_CONFIDENCE = 0.7
CHROMAPRINT_IMAGE = os.getenv(
    "CHROMAPRINT_IMAGE", "ghcr.io/luebke-dev/streamarr-fingerprint:stable"
)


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
    hits = ((left[x + i] ^ right[y + i]).bit_count() <= 8 for i in range(length))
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


def _align_fingerprints(parsed):
    indices = _fingerprint_indices(parsed)
    matches = defaultdict(list)
    for a, b in combinations(parsed, 2):
        left, right = indices[a], indices[b]
        votes = Counter(
            i - j
            for value in left.keys() & right.keys()
            for i in left[value]
            for j in right[value]
        )
        for offset, count in votes.most_common(4):
            if count < 14:
                break
            x, y = max(offset, 0), max(-offset, 0)
            length = min(len(parsed[a]) - x, len(parsed[b]) - y)
            for start, end in _dense_runs(parsed[a], parsed[b], x, y, length):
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
        Detect intros (chromaprint) and outros (black frame + silence) for all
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
            existing = await marker_service.get_effective_markers(target)
            need_intro = existing.intro_start is None
            include_outros = include_outros and existing.outro_start is None
            # A playback request must not launch a full season scan. Reuse nearby
            # cached audio signatures and only write markers for this episode.
            peers = [ep for ep in episodes if ep.guid != target and ep.files]
            peers.sort(key=lambda ep: abs((ep.sequence_number or 0) - (current.sequence_number or 0)))
            episodes = [current, *peers[:2]]
        if len(episodes) < 2 and target is None:
            logger.info(
                "Season %s has fewer than 2 episodes, skipping detection", season_guid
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
            markers = [
                MediaMarkerCreate(
                    marker_type=MarkerType.INTRO,
                    start_seconds=start,
                    end_seconds=end,
                    source=MarkerSource.CHROMAPRINT,
                    confidence=confidence,
                    label=f"Intro {i + 1}" if len(segments) > 1 else None,
                )
                for i, (start, end, confidence) in enumerate(segments)
            ]
            await marker_service.replace_markers(
                uuid.UUID(guid),
                MarkerType.INTRO,
                MarkerSource.CHROMAPRINT,
                markers,
            )
        if by_episode:
            return {
                "detected": len(by_episode),
                "segments": sum(map(len, by_episode.values())),
            }
        return None

    async def _outro_markers(self, episodes, target, marker_service) -> int:
        # --- Outro detection via black frames + silence ---
        outro_stored = 0
        async with ComputingService(self.db) as computing:
            for ep in episodes:
                if target is not None and ep.guid != target:
                    continue
                if not ep.files:
                    continue
                file = ep.files[0]
                if not file.duration or file.duration < OUTRO_ANALYSIS_DURATION:
                    continue
                try:
                    outro_start = await self._detect_outro(
                        computing, file.file_path, file.duration
                    )
                    if outro_start is not None:
                        await marker_service.create_marker(
                            ep.guid,
                            MediaMarkerCreate(
                                marker_type=MarkerType.OUTRO,
                                start_seconds=round(outro_start, 1),
                                end_seconds=round(file.duration, 1),
                                source=MarkerSource.SILENCE,
                                confidence=0.8,
                            ),
                        )
                        outro_stored += 1
                        logger.info(
                            "Detected outro for %s at %.1fs",
                            ep.title,
                            outro_start,
                        )
                except Exception as e:
                    logger.warning("Outro detection failed for %s: %s", ep.guid, e)

        return outro_stored

    async def detect_credits_for_movie(self, media_item_guid: uuid.UUID) -> dict | None:
        """
        Detect credits in a movie using black frame detection.

        Analyzes the last 15 minutes of the movie for black frame transitions
        that typically indicate the start of credits.
        """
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
            credits_start = await self._detect_outro(
                computing, file.file_path, file.duration
            )

        if credits_start is None:
            return {"detected": False}

        marker_service = MediaMarkerService(self.db)
        await marker_service.create_marker(
            media_item_guid,
            MediaMarkerCreate(
                marker_type=MarkerType.CREDITS,
                start_seconds=credits_start,
                end_seconds=file.duration,
                source=MarkerSource.SILENCE,
                confidence=0.8,
            ),
        )

        return {"detected": True, "credits_start": credits_start}

    async def _extract_fingerprint(
        self, computing: ComputingService, file_path: str, duration: float
    ) -> str | None:
        """Extract audio fingerprint using fpcalc in a Docker container."""

        from streamarr.modules.computing.services.computing import build_media_volumes

        volumes = build_media_volumes(
            include_writable_temp=False,
            include_cache=False,
            include_downloads=False,
            read_only=True,
        )

        # Pass the file directly to libavformat. fpcalc defaults to only 120 seconds.
        task_id = None
        try:
            task_id = await computing.start_task(
                image=CHROMAPRINT_IMAGE,
                command=["fpcalc", "-length", str(int(duration)), "-raw", file_path],
                volumes=volumes,
                labels={"task": "chromaprint"},
            )
            for _ in range(150):
                status = await computing.get_task_status(task_id)
                if status == "completed":
                    output = await computing.get_task_logs(task_id)
                    for line in output.splitlines():
                        if line.startswith("FINGERPRINT=") and line[12:].strip():
                            return line
                    break
                if status == "failed":
                    break
                await asyncio.sleep(2)
            logger.warning(
                "Fingerprint extraction did not produce audio data (%s)", status
            )
        except Exception as exc:
            logger.error("Fingerprint extraction error: %s", exc)
        finally:
            if task_id is not None:
                await computing.delete_task(task_id)
        return None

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

    async def _detect_outro(
        self, computing: ComputingService, file_path: str, duration: float
    ) -> float | None:
        """
        Detect outro/credits start using black frame detection on the last
        few minutes of an episode. Most TV episodes transition to credits
        with a brief black frame sequence.

        Returns the timestamp of the outro start, or None.
        """
        import re

        analysis_start = max(0, duration - OUTRO_ANALYSIS_DURATION)

        from streamarr.modules.computing.services.computing import build_media_volumes

        volumes = build_media_volumes(
            include_writable_temp=False,
            include_cache=False,
            include_downloads=False,
            read_only=True,
        )

        # blackdetect: detect black frames (>98% black pixels, min 0.1s duration).
        # Direct argv (no shell) — ``file_path`` is no longer interpolated into
        # an ``sh -c`` string, eliminating the previous injection vector.
        cmd = [
            "-ss",
            str(analysis_start),
            "-t",
            str(int(duration - analysis_start)),
            "-i",
            file_path,
            "-vf",
            "blackdetect=d=0.1:pix_th=0.10:pic_th=0.98",
            "-an",
            "-f",
            "null",
            "-",
        ]

        try:
            task_id = await computing.start_task(
                image=DEFAULT_FFMPEG_IMAGE,
                entrypoint=["/usr/local/bin/ffmpeg"],
                command=cmd,
                volumes=volumes,
                labels={"task": "blackdetect"},
            )

            for _ in range(60):
                status = await computing.get_task_status(task_id)
                if status in ("completed", "failed"):
                    break
                await asyncio.sleep(5)

            output = await computing.get_task_logs(task_id)
            await computing.delete_task(task_id)

            if not output:
                return None

            # Parse blackdetect output:
            # [blackdetect @ ...] black_start:1234.5 black_end:1235.0 black_duration:0.5
            black_events = re.findall(
                r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)\s+black_duration:\s*([\d.]+)",
                output,
            )

            if not black_events:
                return None

            return self._outro_transition(black_events, analysis_start, duration)
        except Exception as e:
            logger.error("Black frame detection error: %s", e)
            return None


    @staticmethod
    def _outro_transition(events, offset, duration):
        # Ignore the final fade to black. Consecutive fades around end cards
        # belong together, so offer the skip from the start of that sequence.
        start = None
        for begin, end, length in reversed(events):
            candidate = offset + float(begin)
            if duration - candidate < 10 or float(length) < 0.2:
                continue
            if duration - candidate > 180:
                break
            if start is not None and start - (offset + float(end)) > 5:
                break
            start = candidate
        return start
