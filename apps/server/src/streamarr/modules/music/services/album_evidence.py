"""Cross-check a complete, numbered album before accepting edition differences."""

from __future__ import annotations

import re

from sqlalchemy import ColumnElement, Text, cast, func, select
from sqlalchemy.dialects.postgresql import ARRAY

from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.music.services.tracks import (
    disc_number,
    music_key,
    same_edition_credit,
    song_title_key,
)
from streamarr.shared.extra_data import load_extra_data

_REMASTER = re.compile(r"\s+\((?:19|20)[0-9]{2} remaster(?:ed)?\)$", re.I)


def _edition_label(song, credit, tags) -> bool:
    """Preserve version names, allowing only a dated mastering suffix in tags."""
    title = song_title_key(song.title)
    raw = tags.get("title", "")
    return bool(
        title
        and title in {song_title_key(raw), song_title_key(_REMASTER.sub("", raw))}
        and same_edition_credit(credit, song.title, tags)
    )


def _position(song, evidence, artist):
    """Use original tags, never display labels inferred from file names."""
    tags, info = evidence.tags, evidence.info
    extra = load_extra_data(song)
    if not (
        evidence.track
        and evidence.track == song.sequence_number
        and evidence.disc == disc_number(song)
        and evidence.recording_ids_agree(extra)
        and music_key(tags.get("albumartist", "")) == music_key(artist)
    ):
        return None
    code = tags.get("isrc", "").replace("-", "").strip().upper()
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}[0-9]{7}", code):
        return None
    try:
        duration = int(extra.get("duration_ms"))
        actual = int(info.get("duration_ms"))
    except (TypeError, ValueError, OverflowError):
        return None
    if min(actual, duration) <= 0:
        return None
    known = code in (extra.get("isrcs") or ())
    # A known recording may have a few extra seconds of mastering silence.
    # An unlisted code requires much closer agreement, even on a long track.
    delta = abs(duration - actual)
    limit = min(5000, duration // 50) if known else min(1000, duration // 100)
    if delta > limit and not (known and delta <= 2000):
        return None
    credit = extra.get("artist") or song.description or artist
    exact = music_key(tags.get("title", "")) == music_key(song.title) and music_key(
        tags.get("artist", "")
    ) == music_key(credit)
    if not exact and not _edition_label(song, credit, tags):
        return None
    return code, known, delta, not exact


async def _claimed(db, codes) -> bool:
    """An unlisted ISRC already attributed elsewhere cannot identify this song."""
    if not codes:
        return False
    isrcs = MediaItem.extra_data["isrcs"]
    match: ColumnElement[bool]
    if db.get_bind().dialect.name == "postgresql":
        match = func.jsonb_exists_any(isrcs, cast(sorted(codes), ARRAY(Text)))
    else:
        entries = func.json_each(isrcs).table_valued("value")
        match = (
            select(1).select_from(entries).where(entries.c.value.in_(codes)).exists()
        )
    query = select(MediaItem.guid).where(MediaItem.media_type == MediaType.SONGS, match)
    return bool(await db.scalar(query.exists().select()))


async def complete_album(db, verified, songs, artist):
    """Only rescue a unique, complete track list with independent ISRC anchors."""
    if len(songs) < 3 or len(verified) != len(songs) or not artist:
        return {}
    slots = {(disc_number(s), s.sequence_number): s for s in songs}
    if len(slots) != len(songs):
        return {}
    known = 0
    edition_labels = False
    max_delta = 0
    codes = set()
    unlisted = set()
    matches = {}
    for path, (_, evidence, _) in verified.items():
        song = slots.pop((evidence.disc, evidence.track), None)
        if song is None or not (row := _position(song, evidence, artist)):
            return {}
        code, listed, delta, label_variant = row
        max_delta = max(max_delta, delta)
        edition_labels |= label_variant
        if code in codes:
            return {}
        codes.add(code)
        if listed and delta <= 2000 and evidence.matches(song, artist):
            known += 1
        else:
            if not listed:
                unlisted.add(code)
            matches[path] = song.guid
    # Never stack two kinds of uncertainty. Different label spellings require
    # every ISRC to be known, unique, and every duration to match within 100 ms.
    if edition_labels and (unlisted or max_delta > 100):
        return {}
    # A majority of independently identified, correctly timed tracks is
    # required. A compilation or incomplete pack must pass ordinary checks.
    if not matches or known * 3 < len(songs) * 2 or await _claimed(db, unlisted):
        return {}
    return matches
