"""Safe local NFO and artwork discovery for library scans.

This is a Streamarr-native provider contract. It intentionally implements the
widely used Kodi/Jellyfin file conventions without depending on Jellyfin code.
"""

from __future__ import annotations

import asyncio
import os
import re
import stat
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from streamarr.infrastructure.storage.files import open_regular_file, pinned_directory
from streamarr.modules.metadata.providers.base import MetadataBase

_MAX_NFO_BYTES = 2 * 1024 * 1024
_PROVIDER_ID_RE = re.compile(
    r"(?:(?P<brace>\{)|\[)(?P<provider>tmdb|tvdb|imdb)(?:id)?-"
    r"(?P<value>(?:tt)?[0-9]+)(?(brace)\}|\])",
    re.IGNORECASE,
)
_LOCK_FIELD_MAP = {
    "name": "title",
    "title": "title",
    "originaltitle": "original_title",
    "overview": "description",
    "plot": "description",
    "tagline": "tagline",
    "premieredate": "release_date",
    "releasedate": "release_date",
    "officialrating": "content_rating",
    "images": "poster_path",
}


@dataclass(slots=True)
class LocalMetadata:
    values: dict[str, Any] = field(default_factory=dict)
    external_ids: dict[str, str] = field(default_factory=dict)
    locked_fields: set[str] = field(default_factory=set)
    poster_path: Path | None = None
    backdrop_path: Path | None = None
    source_path: Path | None = None


def provider_ids_from_name(value: str) -> dict[str, str]:
    """Read both [tmdbid-123] and {tmdb-123} without guessing on conflicting IDs."""
    ids: dict[str, set[str]] = {}
    for match in _PROVIDER_ID_RE.finditer(value):
        provider, external = match["provider"].lower(), match["value"].lower()
        if external.startswith("tt") and provider != "imdb":
            continue
        ids.setdefault(provider, set()).add(external)
    return {key: next(iter(values)) for key, values in ids.items() if len(values) == 1}


def clean_provider_ids(value: str) -> str:
    return re.sub(r"\s+", " ", _PROVIDER_ID_RE.sub("", value)).strip()


def _first_text(root: ET.Element, *names: str) -> str | None:
    for name in names:
        element = root.find(name)
        if element is not None and element.text and element.text.strip():
            return element.text.strip()
    return None


def _nfo_candidates(media_path: Path, library_type: str) -> list[Path]:
    candidates = [media_path.with_suffix(".nfo")]
    if library_type.upper() == "MOVIES":
        candidates.append(media_path.parent / "movie.nfo")
    elif library_type.upper() == "SHOWS":
        candidates.extend(
            [media_path.parent / "episode.nfo", media_path.parent.parent / "tvshow.nfo"]
        )
    return list(dict.fromkeys(candidates))


def _regular_sidecar(directory: int, name: str) -> bool:
    if not name or Path(name).name != name or name in {".", ".."}:
        return False
    try:
        return stat.S_ISREG(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode)
    except OSError:
        return False


def _find_artwork(directory: Path, fd: int, stems: tuple[str, ...]) -> Path | None:
    for stem in stems:
        for extension in (".jpg", ".jpeg", ".png", ".webp", ".avif"):
            name = f"{stem}{extension}"
            if _regular_sidecar(fd, name):
                return directory / name
    return None


def _sidecars(media: Path, kind: str, root: Path, result: LocalMetadata) -> Path | None:
    directory = media.parent
    candidates = _nfo_candidates(media, kind)
    with pinned_directory(directory) as fd:
        result.poster_path = _find_artwork(
            directory, fd, ("poster", "folder", "cover", media.stem + "-poster")
        )
        result.backdrop_path = _find_artwork(
            directory, fd, ("backdrop", "fanart", "background", "art")
        )
        for path in candidates:
            if path.parent == directory and _regular_sidecar(fd, path.name):
                return path
    for path in candidates:
        if path.parent != directory and path.is_relative_to(root):
            with pinned_directory(path.parent) as fd:
                if _regular_sidecar(fd, path.name):
                    return path
    return None


def read_local_metadata(media_path: Path, library_type: str, *, root: Path) -> LocalMetadata:
    if (
        not root.is_absolute() or ".." in media_path.parts or ".." in root.parts
        or not media_path.parent.is_relative_to(root) or not media_path.name
    ):
        return LocalMetadata()
    result = LocalMetadata(external_ids=provider_ids_from_name(str(media_path)))
    try:
        nfo = _sidecars(media_path, library_type, root, result)
    except (OSError, ValueError):
        return result
    if nfo is not None:
        try:
            with open_regular_file(nfo) as stream:
                raw = stream.read(_MAX_NFO_BYTES + 1)
            if len(raw) <= _MAX_NFO_BYTES and b"<!DOCTYPE" not in raw.upper():
                document = ET.fromstring(raw)
                mapping = {
                    "title": ("title", "name", "localtitle"),
                    "original_title": ("originaltitle",),
                    "description": ("plot", "outline", "review"),
                    "tagline": ("tagline",),
                    "content_rating": ("mpaa", "customrating"),
                    "year": ("year",),
                    "release_date": ("premiered", "releasedate", "aired"),
                }
                for target, names in mapping.items():
                    value = _first_text(document, *names)
                    if value:
                        result.values[target] = value

                for unique_id in document.findall("uniqueid"):
                    provider = (unique_id.attrib.get("type") or "").lower()
                    if provider and unique_id.text and unique_id.text.strip():
                        result.external_ids[provider] = unique_id.text.strip()
                for provider in ("tmdb", "tvdb", "imdb"):
                    value = _first_text(document, f"{provider}id", f"{provider}_id")
                    if value:
                        result.external_ids[provider] = value

                locked = _first_text(document, "lockedfields")
                if locked:
                    result.locked_fields.update(
                        _LOCK_FIELD_MAP.get(part.strip().lower(), part.strip().lower())
                        for part in re.split(r"[,|]", locked)
                        if part.strip()
                    )
                if (_first_text(document, "lockdata") or "").lower() in {"true", "1", "yes"}:
                    result.locked_fields.update(result.values)
                result.source_path = nfo
        except (OSError, ValueError, ET.ParseError):
            # A malformed optional sidecar must not make the physical scan fail.
            pass

    return result


class LocalMetadataProvider(MetadataBase):
    """Provider facade used by the existing metadata registry/admin UI."""

    async def search(self, query: str, **kwargs) -> list[dict[str, Any]]:
        return []

    async def get_details(self, media_id: str | int, **kwargs) -> dict[str, Any]:
        # A remote metadata identifier alone never grants filesystem access.
        root = kwargs.get("library_root")
        if not isinstance(root, Path):
            return {}
        metadata = await asyncio.to_thread(
            read_local_metadata, Path(str(media_id)), str(kwargs.get("media_type") or "MOVIES"),
            root=root,
        )
        return {**metadata.values, "external_ids": metadata.external_ids}

    @staticmethod
    def get_config_schema() -> dict[str, Any]:
        return {}
