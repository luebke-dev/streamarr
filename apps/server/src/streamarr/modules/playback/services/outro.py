"""Find a closing sequence on the source timeline, before any final end cards."""

import logging
import math
import re
from typing import NamedTuple

from streamarr.modules.computing.services.computing import ComputingService
from streamarr.modules.playback.services.chapters import ChapterRead

logger = logging.getLogger(__name__)

ANALYSIS_SECONDS = 300
_CREDITS = {
    "credits",
    "end credits",
    "closing credits",
    "end titles",
    "abspann",
    "outro",
}
_AFTER_CREDITS = (
    "post credits",
    "post-credits",
    "after credits",
    "after-credits",
    "preview",
    "vorschau",
)
_BLACK = re.compile(
    r"black_start:\s*(\d+(?:\.\d+)?)\s+black_end:\s*(\d+(?:\.\d+)?)\s+black_duration:\s*(\d+(?:\.\d+)?)"
)


class Interval(NamedTuple):
    start: float
    end: float

    @property
    def length(self) -> float:
        return self.end - self.start


def _chapter_bounds(
    chapters: list[ChapterRead], index: int, duration: float
) -> Interval | None:
    chapter = chapters[index]
    # Explicit chapters can be shorter than a final fade or longer than the
    # analysis window. Limit chapter-based skips to the last fifth.
    if not duration * 0.8 <= chapter.start_seconds < duration:
        return None
    end = chapters[index + 1].start_seconds if index + 1 < len(chapters) else duration
    if not chapter.start_seconds < end <= duration:
        return None
    if chapter.end_seconds is not None and abs(chapter.end_seconds - end) > 1:
        return None
    return Interval(chapter.start_seconds, end)


def _named_credits(chapters: list[ChapterRead], duration: float) -> Interval | None:
    for index in reversed(range(len(chapters))):
        if (chapters[index].title or "").strip().casefold() in _CREDITS:
            bounds = _chapter_bounds(chapters, index, duration)
            if bounds:
                # Leave later previews and post-credits scenes playable.
                return bounds
    return None


def _closing_sequence(
    fades: list[Interval], duration: float, *, episode: bool
) -> float | None:
    if not fades:
        return None
    # Keep neighbouring fades together, even if a run of end cards is all we have.
    index = len(fades) - 1
    while index and fades[index].start - fades[index - 1].end <= 5:
        index -= 1
    tail = fades[index]
    if not episode or not index:
        return tail.start

    # A roll on a dark background can register as long stretches of black.
    # Require two stretches, with more black than gap, close to the last cards.
    runs = [fade for fade in fades if fade.length >= 10]
    if len(runs) >= 2:
        first, second = runs[-2:]
        gap = second.start - first.end
        if tail.start - second.end <= 30 and gap <= min(
            30, first.length + second.length
        ):
            return min(tail.start, first.start)

    if duration - tail.start <= 30 and tail.length >= 2:
        # A long blackout at the end can separate the credits from a studio
        # card. Only extend through a sustained, uninterrupted credit sequence
        # bookended by long blackouts, never across an ordinary scene change.
        opening = fades[index - 1]
        if opening.length >= 2 and tail.start - opening.end >= 30:
            return opening.start
    return tail.start


async def detect_outro(
    computing: ComputingService,
    file_path: str,
    duration: float,
    *,
    episode_chapters: list[ChapterRead] | None = None,
) -> Interval | None:
    """Movies use the end-card cluster. Episodes can also use chapters or paired fades."""
    if not math.isfinite(duration) or duration <= 0:
        return None
    episode = episode_chapters is not None
    if episode_chapters:
        # Muxers can leave empty chapter entries beyond the actual video.
        episode_chapters = [c for c in episode_chapters if c.start_seconds < duration]
    chapter = None
    if episode_chapters:
        named = _named_credits(episode_chapters, duration)
        if named:
            return named
        title = (episode_chapters[-1].title or "").strip().casefold()
        if title.startswith(_AFTER_CREDITS):
            return None
        chapter = _chapter_bounds(episode_chapters, len(episode_chapters) - 1, duration)

    # FFmpeg reports times relative to the integer seek position it actually received.
    offset = max(0, int(duration) - ANALYSIS_SECONDS)
    window = math.ceil(duration - offset)
    try:
        output = await computing.analyze(
            file_path, "blackdetect", start=offset, duration=window
        )
    except Exception:
        logger.exception("Black frame analysis failed")
        return None

    max_length = min(180, duration * 0.2) if episode else 180
    fades = [
        Interval(offset + float(start), offset + float(end))
        for start, end, length in _BLACK.findall(output.decode(errors="replace"))
        if float(length) >= 0.2
        and 10 <= duration - (offset + float(start)) <= max_length
        and float(start) < float(end) <= window
    ]
    # A numbered chapter is not evidence by itself. Allow a little timestamp
    # rounding at the fade and never snap across a later chapter boundary.
    if chapter:
        if any(f.start - 0.5 <= chapter.start <= f.end + 0.5 for f in fades):
            return chapter
        fades = [f for f in fades if f.start >= chapter.start]
    start = _closing_sequence(fades, duration, episode=episode)
    return Interval(start, duration) if start is not None else None
