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
_AFTER_CREDITS = ("post credits", "post-credits", "after credits", "after-credits")
_BLACK = re.compile(
    r"black_start:\s*(\d+(?:\.\d+)?)\s+black_end:\s*(\d+(?:\.\d+)?)\s+black_duration:\s*(\d+(?:\.\d+)?)"
)


class _Fade(NamedTuple):
    start: float
    end: float


def _last_chapter(
    chapters: list[ChapterRead] | None, duration: float
) -> ChapterRead | None:
    if not chapters:
        return None
    last = chapters[-1]
    if not 10 <= duration - last.start_seconds <= 180:
        return None
    if last.end_seconds is not None and abs(last.end_seconds - duration) > 1:
        return None
    return last


def _closing_sequence(
    fades: list[_Fade], duration: float, *, episode: bool
) -> float | None:
    if not fades:
        return None
    # Keep neighbouring fades together, even if a run of end cards is all we have.
    index = len(fades) - 1
    while index and fades[index].start - fades[index - 1].end <= 5:
        index -= 1
    tail = fades[index]
    if episode and index and duration - tail.start <= 30 and tail.end - tail.start >= 2:
        # A long blackout at the end can separate the credits from a studio
        # card. Only extend through a sustained, uninterrupted credit sequence
        # bookended by long blackouts, never across an ordinary scene change.
        opening = fades[index - 1]
        if opening.end - opening.start >= 2 and tail.start - opening.end >= 30:
            return opening.start
    return tail.start


async def detect_outro(
    computing: ComputingService,
    file_path: str,
    duration: float,
    *,
    episode_chapters: list[ChapterRead] | None = None,
) -> float | None:
    """Movies use the end-card cluster. Episodes can also use chapters or paired fades."""
    chapter = _last_chapter(episode_chapters, duration)
    if chapter:
        title = (chapter.title or "").strip().casefold()
        if title in _CREDITS:
            return chapter.start_seconds
        if title.startswith(_AFTER_CREDITS):
            # The player jumps to the end of the episode. Preserve the final scene.
            return None

    # FFmpeg reports times relative to the integer seek position it actually received.
    offset = max(0, int(duration) - ANALYSIS_SECONDS)
    try:
        output = await computing.analyze(
            file_path,
            "blackdetect",
            start=offset,
            duration=max(1, math.ceil(duration - offset)),
        )
    except Exception:
        logger.exception("Black frame analysis failed")
        return None

    fades = [
        _Fade(offset + float(start), offset + float(end))
        for start, end, length in _BLACK.findall(output.decode(errors="replace"))
        if float(length) >= 0.2 and 10 <= duration - (offset + float(start)) <= 180
    ]
    # A numbered chapter is not evidence by itself. Allow a little timestamp
    # rounding at the fade and never snap across a later chapter boundary.
    if chapter:
        if any(f.start - 0.5 <= chapter.start_seconds <= f.end + 0.5 for f in fades):
            return chapter.start_seconds
        fades = [f for f in fades if f.start >= chapter.start_seconds]
    return _closing_sequence(fades, duration, episode=episode_chapters is not None)
