"""Track identity, ordering and local metadata shared by scans and imports."""

from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path
from typing import Any, TypeGuard

from streamarr.shared.extra_data import load_extra_data

AUDIO_EXTENSIONS = {
    ".mp3",
    ".flac",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".wav",
    ".wma",
    ".ape",
    ".alac",
}
_DISC_FOLDER = re.compile(r"(?:cd|dis[ck])[\s._-]*(\d{1,3})", re.I)
_GUEST_CREDIT = re.compile(r"[\[(](?:feat(?:uring)?|ft)\.?\s+([^\[\]()]+)[\])]", re.I)
_FEATURED_ARTIST = re.compile(r" (?:feat(?:uring)?|ft) ")
# Includes the D-TT prefix written by the library importer. A title like 1979
# with no separator and no following text is not a track number.
_NUMBERED = re.compile(r"^(?:(\d{1,2})-)?(\d{1,3})(?:\s*[-._]\s*|\s+(?=\D))(.+)$")


def positive_number(value: object) -> int | None:
    """Parse conventional number/total tags without accepting totals as positions."""
    head = str(value).partition("/")[0].strip()
    if head.isdecimal() and len(head) <= 5 and int(head):
        return int(head)
    return None


def disc_number(item) -> int:
    return positive_number(load_extra_data(item).get("disc_number")) or 1


def catalog_spellings(title: str) -> set[str]:
    """Look up common MusicBrainz hyphens with exact indexed comparisons."""
    plain = title.replace("‐", "-").replace("‑", "-")
    return {title, plain, plain.replace("-", "‐"), plain.replace("-", "‑")}


def name_key(title: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def music_key(value: str) -> str:
    """Comparable tokens for file tags, catalog names and indexer release titles."""
    folded = unicodedata.normalize("NFKD", value.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", folded).split())


def song_title_key(title: str) -> str:
    """Keep version names but ignore optional parenthesized guest credits."""
    return music_key(_GUEST_CREDIT.sub(" ", title))


def _credit_parts(artist: str, title: str) -> tuple[str, str] | None:
    """Track tags often put a featured artist in the title instead of ARTIST."""
    main, *guests = _FEATURED_ARTIST.split(music_key(artist), maxsplit=1)
    guests.extend(music_key(value) for value in _GUEST_CREDIT.findall(title))
    if not main or len(set(guests)) > 1:
        return None  # The guest named by the title disagrees with ARTIST.
    return main, guests[0] if guests else ""


def same_edition_credit(credit: str, title: str, tags: dict[str, str]) -> bool:
    """Compare minor tag spelling variations *only* for a verified full edition."""
    expected = _credit_parts(credit, title)
    actual = _credit_parts(tags.get("artist", ""), tags.get("title", ""))
    if not expected or not actual:
        return False
    main, guests = expected
    other = actual[1]
    # A collective may be credited as ARTIST with the complete lineup named in
    # TITLE. Require the exact album artist and both sides of the catalog credit.
    if (
        guests
        and main == music_key(tags.get("albumartist", ""))
        and other in {f"{guests} {main}", f"{main} {guests}"}
    ):
        return True
    if main != actual[0]:
        return False
    if guests == other:
        return True
    if not (guests and other):
        return False
    left, right = guests.split(), other.split()
    # Permit a single abbreviated surname or extra initial within a list.
    # A shared first name or a single initial is insufficient.
    if len(left) > len(right):
        left, right = right, left
    if len(left) < 3 or sum(len(word) > 2 for word in left) < 2:
        return False
    if len(left) < len(right):
        return any(
            len(word) == 1 and right[:i] + right[i + 1 :] == left
            for i, word in enumerate(right)
        )
    return left[:-1] == right[:-1] and (
        left[-1] == right[-1][0] or right[-1] == left[-1][0]
    )


def compatible_credits(artist: str, title: str, info: dict) -> bool:
    expected = _credit_parts(artist, title)
    actual = _credit_parts(info["artist"], info["title"])
    if not expected or not actual or expected[0] != actual[0]:
        return False
    if expected[1] and actual[1]:
        return expected[1] == actual[1]
    # One side may omit a bracketed title suffix, never part of ARTIST.
    return music_key(artist) == music_key(info["artist"])


def same_recording_without_guest(item, info: dict) -> bool:
    """Compare two titles at the same album position when one omits a guest."""
    catalog, tagged = item.title, info["title"]
    if bool(_GUEST_CREDIT.search(catalog)) == bool(_GUEST_CREDIT.search(tagged)):
        return False
    title = song_title_key(catalog)
    if not title or title != song_title_key(tagged):
        return False
    extra = load_extra_data(item)
    if (artist := extra.get("artist")) and not compatible_credits(
        artist, catalog, info
    ):
        return False
    return similar_duration(extra.get("duration_ms"), info.get("duration_ms"))


def similar_duration(catalog_ms, tagged_ms) -> bool:
    if catalog_ms is None or tagged_ms is None:
        return False
    try:
        expected = int(catalog_ms)
        actual = int(tagged_ms)
    except (TypeError, ValueError, OverflowError):
        return False
    return min(expected, actual) > 0 and abs(expected - actual) <= 2000


def music_query_words(value: str) -> list[str]:
    """Accept an optional spaced separator without splitting names like Wu-Tang."""
    parts = [word for word in value.split() if word not in {"-", "–", "—"}]
    return parts or [value]


def album_order(track) -> tuple:
    number = positive_number(track.sequence_number)
    return (
        disc_number(track),
        number is None,
        number or 0,
        name_key(track.title),
        str(track.guid),
    )


def track_from_path(path: Path, root: Path) -> dict[str, Any]:
    """Use directory names only as a fallback for missing audio tags."""
    folders = path.relative_to(root).parts[:-1]
    disc_dir = _DISC_FOLDER.fullmatch(folders[-1]) if folders else None
    if disc_dir:
        folders = folders[:-1]
    match = _NUMBERED.match(path.stem)
    return {
        "title": match[3].strip() if match else path.stem,
        "artist": folders[0] if len(folders) >= 2 else "Unknown Artist",
        "album": folders[1] if len(folders) >= 2 else "Unknown Album",
        "track": positive_number(match[2]) if match else None,
        "disc_number": (positive_number(match[1]) if match else None)
        or (positive_number(disc_dir[1]) if disc_dir else None)
        or 1,
    }


async def probe_track(path: Path, *, required=False) -> dict | None:
    """Keep the same bounded file-only probe and stream schema used by playback."""
    from streamarr.modules.computing.services.media_probe import probe_local_file
    from streamarr.modules.libraries.types.base import structure_probe_data

    raw = await probe_local_file(str(path), required=required)
    if not raw:
        return None
    data = structure_probe_data(raw)
    return data if data["audio_streams"] else None


def track_tag_items(probe: dict | None):
    """ID3/MP4 format tags and Vorbis comments on the audio stream."""
    probe = probe or {}
    streams = probe.get("audio_streams")
    audio = streams[0] if isinstance(streams, list) and streams else None
    for source in (audio, probe.get("format")):
        fields = source.get("tags") if isinstance(source, dict) else None
        if not isinstance(fields, dict):
            continue
        for key, value in fields.items():
            if isinstance(value, str) and value.strip():
                yield re.sub(r"[\s_-]+", "", key.casefold()), value.strip()


def track_tags(probe: dict | None) -> dict[str, str]:
    return dict(track_tag_items(probe))


def _is_level(value: object) -> TypeGuard[float]:
    # Stored JSON may also contain booleans, which are int subclasses.
    return type(value) in (int, float)


def validated_gain(values: object) -> dict[str, float]:
    """Only propagate supported levels and their corresponding linear peaks."""
    if not isinstance(values, dict):
        return {}
    result = {}
    for kind in ("track", "album"):
        gain = values.get(f"{kind}_db")
        if not _is_level(gain) or not -60 <= gain <= 30:
            continue
        result[f"{kind}_db"] = gain
        peak = values.get(f"{kind}_peak")
        if _is_level(peak) and 0 < peak <= 16:
            result[f"{kind}_peak"] = peak
    return result


def replay_gain(tags: dict[str, str]) -> dict[str, float]:
    """Read dB gains and linear peaks from normalized ReplayGain tags."""
    values = {}
    for kind in ("track", "album"):
        raw = tags.get(f"replaygain{kind}gain", "")
        try:
            values[f"{kind}_db"] = float(raw.casefold().removesuffix("db").strip())
            values[f"{kind}_peak"] = float(tags.get(f"replaygain{kind}peak", ""))
        except (ValueError, OverflowError):
            continue
    return validated_gain(values)


def tagged_track(fallback: dict, probe: dict | None) -> dict:
    tags = track_tags(probe)
    fmt = (probe or {}).get("format") or {}
    artist = tags.get("artist") or tags.get("albumartist") or fallback.get("artist")
    info = {
        **fallback,
        "title": tags.get("title") or fallback["title"],
        "artist": artist or "Unknown Artist",
        "album_artist": tags.get("albumartist")
        or fallback.get("album_artist")
        or artist
        or "Unknown Artist",
        "album": tags.get("album") or fallback.get("album") or "Unknown Album",
        "track": positive_number(tags.get("track") or tags.get("tracknumber"))
        or fallback.get("track"),
        "disc_number": positive_number(tags.get("disc") or tags.get("discnumber"))
        or positive_number(fallback.get("disc_number"))
        or 1,
    }
    date = tags.get("date") or tags.get("year") or ""
    if re.match(r"[1-9]\d{3}(?:\D|$)", date):
        info["year"] = int(date[:4])
    if gain := replay_gain(tags):
        info["replay_gain"] = gain
    if tags.get("genre"):
        info["genre"] = tags["genre"]
    try:
        duration = float(fmt.get("duration") or 0)
        if math.isfinite(duration) and 0 < duration < 2**31:
            info["duration_ms"] = round(duration * 1000)
    except (ValueError, TypeError):
        pass
    return info
