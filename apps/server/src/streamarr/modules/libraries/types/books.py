"""Unified Books library plugin — ebooks and audiobooks.

Handles both ebooks (.epub, .pdf, .mobi, …) and audiobooks (.m4b, .mp3, …)
as a single library.  The hierarchy is flat: each BOOKS item is one title.
Audiobook chapters are tracked as AUDIOBOOK_CHAPTERS children.
"""

import asyncio
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.libraries.types.base import LibraryBase

logger = logging.getLogger(__name__)

EBOOK_EXTENSIONS = {
    ".epub", ".pdf", ".mobi", ".azw", ".azw3",
    ".cbz", ".cbr", ".cb7", ".cbt", ".djvu", ".fb2", ".lit", ".txt",
}
AUDIOBOOK_EXTENSIONS = {
    ".m4b", ".m4a", ".mp3", ".aax", ".aa",
    ".flac", ".ogg", ".opus", ".wma", ".aac",
}
ALL_EXTENSIONS = EBOOK_EXTENSIONS | AUDIOBOOK_EXTENSIONS


def _epub_metadata(path: Path) -> dict[str, str]:
    """Read only bounded XML entries from the archive, without extracting files."""
    with zipfile.ZipFile(path) as archive:
        def xml(name: str) -> ET.Element:
            if archive.getinfo(name).file_size > 2 * 1024 * 1024:
                raise ValueError("EPUB metadata exceeds 2 MiB")
            return ET.fromstring(archive.read(name))

        package = None
        if "META-INF/container.xml" in archive.namelist():
            root = xml("META-INF/container.xml").find(".//{*}rootfile")
            if root is not None:
                package = root.get("full-path")
        if not package:
            package = next((name for name in archive.namelist() if name.lower().endswith(".opf")), None)
        if not package:
            return {}
        metadata = xml(package).find(".//{*}metadata")
        if metadata is None:
            return {}
        fields = {}
        for tag, key in (("title", "title"), ("creator", "author"), ("language", "language")):
            value = metadata.findtext("{*}" + tag)
            if value and value.strip():
                fields[key] = value.strip()
        return fields


def book_file_order(name: str):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", name)]


def _scan_books(root: Path) -> list[dict[str, Any]]:
    # Keep alternate ebook formats together. A directory can contain many
    # separate books, whereas split audio tracks form a single audiobook.
    groups: dict[tuple[Path, str, str], list[Path]] = {}
    for path in root.rglob("*"):
        ext = path.suffix.lower()
        if ext not in ALL_EXTENSIONS or path.is_symlink() or not path.is_file():
            continue
        audio = ext in AUDIOBOOK_EXTENSIONS
        title = path.parent.name if audio and path.parent != root else path.stem
        key = (path.parent, "audiobook" if audio else "ebook", title)
        groups.setdefault(key, []).append(path)

    items = []
    for (folder, kind, title), files in sorted(groups.items()):
        files.sort(key=lambda file: book_file_order(file.name))
        item: dict[str, Any] = {
            "path": str(folder), "title": title, "type": kind,
            "files": [{"path": str(f), "name": f.name} for f in files],
        }
        epub = next((f for f in files if f.suffix.lower() == ".epub"), None)
        if epub:
            try:
                item.update(_epub_metadata(epub))
            except (OSError, KeyError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile):
                logger.debug("Cannot read EPUB metadata for %s", epub, exc_info=True)
        items.append(item)
    return items


class BookLibraryPlugin(LibraryBase):
    """Plugin for managing books — ebooks and audiobooks in one library."""

    def get_name(self) -> str:
        return "Book Library"

    def get_library_type(self) -> str:
        return "BOOKS"

    def get_media_item_types(self) -> list[dict[str, Any]]:
        return [
            {"name": "AUTHORS", "label": "Author", "parent_type": None},
            {"name": "BOOKS", "label": "Book", "parent_type": "AUTHORS"},
            {"name": "AUDIOBOOK_CHAPTERS", "label": "Chapter", "parent_type": "BOOKS"},
        ]

    async def handle_completed_download(self, *, download_context, files, db):
        from streamarr.modules.acquisition.services.upgrade_interfaces import (
            link_media_file_to_release,
        )
        from streamarr.modules.media.models.media import AvailabilityStatus, MediaFile
        from streamarr.modules.playback.services.source_selection import (
            registered_files,
        )

        item = download_context["media_item"]
        release = download_context.get("release")
        registered = []
        paths = dict.fromkeys(path for path in files if path.suffix.lower() in ALL_EXTENSIONS)
        existing = await registered_files(db, paths)
        for path in paths:
            owners = existing.get(path, ())
            if path.is_symlink() or any(row.media_item_guid != item.guid for row in owners):
                continue
            info = await self.probe_media_file(str(path))
            if not info.get("file_size") or (path.suffix.lower() == ".epub" and not info.get("title")):
                continue
            row = owners[0] if owners else None
            if row is None:
                row = MediaFile(media_item_guid=item.guid, file_path=str(path), file_name=path.name)
                db.add(row)
            row.file_size = info["file_size"]
            row.format = info["format"]
            row.probe_data = json.dumps(info)
            if release is not None:
                await link_media_file_to_release(db, row, release, item.media_type)
            registered.append(row)
        if not registered:
            return {"success": False, "error": "No readable book files"}
        item.availability_status = AvailabilityStatus.AVAILABLE
        await db.commit()
        if not download_context.get("manual"):
            for row in registered:
                await self.finalize_import_location(row, db)
        return {"success": True, "files_imported": len(registered)}

    async def get_default_path(self) -> str:
        return "/library/books"

    async def validate_path(self, path: str) -> bool:
        try:
            p = Path(path)
            if p.exists():
                return p.is_dir()
            return p.parent.exists() and os.access(p.parent, os.W_OK)
        except Exception as e:
            logger.error("Error validating book library path %s: %s", path, e)
            return False

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    async def get_library_stats(self, path: str) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "path": path,
            "file_count": 0,
            "total_size": 0,
            "ebook_count": 0,
            "audiobook_count": 0,
            "file_types": {},
        }
        try:
            p = Path(path)
            if not p.exists():
                return stats
            for f in p.rglob("*"):
                if not f.is_file():
                    continue
                ext = f.suffix.lower()
                if ext not in ALL_EXTENSIONS:
                    continue
                stats["file_count"] += 1
                stats["total_size"] += f.stat().st_size
                stats["file_types"][ext] = stats["file_types"].get(ext, 0) + 1
                if ext in EBOOK_EXTENSIONS:
                    stats["ebook_count"] += 1
                else:
                    stats["audiobook_count"] += 1
        except Exception as e:
            logger.error("Error getting book library stats: %s", e)
        return stats

    # ------------------------------------------------------------------
    # File handling
    # ------------------------------------------------------------------

    async def get_supported_extensions(self) -> list[str]:
        return sorted(ALL_EXTENSIONS)

    async def validate_media_file(self, file_path: str) -> bool:
        return Path(file_path).suffix.lower() in ALL_EXTENSIONS

    async def scan_library(self, path: str) -> list[dict[str, Any]]:
        return await asyncio.to_thread(_scan_books, Path(path))

    # ------------------------------------------------------------------
    # Release metadata & scoring
    # ------------------------------------------------------------------

    async def extract_release_metadata(self, release_title: str) -> dict[str, Any]:
        """Parse a book release title for format, quality, etc."""
        title_lower = release_title.lower()

        # Detect format
        book_format = "unknown"
        if any(ext in title_lower for ext in (".epub", "epub")):
            book_format = "epub"
        elif any(ext in title_lower for ext in (".pdf", "pdf")):
            book_format = "pdf"
        elif any(ext in title_lower for ext in (".mobi", "mobi", ".azw")):
            book_format = "mobi"
        elif any(ext in title_lower for ext in (".m4b", "m4b", "audiobook")):
            book_format = "audiobook"
        elif any(ext in title_lower for ext in (".mp3", "mp3")):
            book_format = "mp3_audiobook"
        elif any(ext in title_lower for ext in (".cbz", ".cbr", "comic")):
            book_format = "comic"

        # Detect language
        languages = ReleaseParser.extract_languages(release_title)

        # Detect if retail/scan
        is_retail = any(kw in title_lower for kw in ("retail", "official", "hq"))
        is_scan = any(kw in title_lower for kw in ("scan", "ocr"))

        return {
            "original_title": release_title,
            "format": book_format,
            "languages": languages,
            "is_retail": is_retail,
            "is_scan": is_scan,
            "release_group": ReleaseParser.extract_release_group(release_title),
        }

    async def score_release(
        self, metadata: dict[str, Any], preferences: dict[str, Any] | None = None
    ) -> float:
        """Score a book release 0-100."""
        score = 50.0
        fmt = metadata.get("format", "unknown")

        # Format scoring
        format_scores = {
            "epub": 25.0,
            "audiobook": 20.0,
            "mp3_audiobook": 15.0,
            "pdf": 10.0,
            "mobi": 8.0,
            "comic": 12.0,
            "unknown": 0.0,
        }
        score += format_scores.get(fmt, 0.0)

        # Quality bonuses
        if metadata.get("is_retail"):
            score += 10.0
        if metadata.get("is_scan"):
            score -= 15.0

        # Language matching
        languages = metadata.get("languages", [])
        if "de" in languages or "german" in [language.lower() for language in languages]:
            score += 10.0
        if "en" in languages or "english" in [language.lower() for language in languages]:
            score += 5.0

        return max(0.0, min(100.0, score))

    # ------------------------------------------------------------------
    # Naming
    # ------------------------------------------------------------------

    def get_naming_schema(self) -> dict[str, Any]:
        return {
            "variables": [
                {"name": "author", "description": "Book author"},
                {"name": "title", "description": "Book title"},
                {"name": "year", "description": "Publication year"},
            ],
            "defaults": {
                "author_folder": "{author}",
                "book_file": "{author} - {title}",
            },
            "options": {
                "replace_illegal_characters": True,
                "colon_replacement": " -",
            },
        }

    def get_settings_schema(self) -> dict[str, Any]:
        return {
            "enable_library": {"default": True, "key": "enabled"},
            "library_path": {"default": "/library/books"},
            "enable_on_demand_downloads": {"default": True},
        }

    def get_preview_data(self) -> dict[str, Any]:
        return {
            "author": "Frank Herbert",
            "title": "Dune",
            "year": 1965,
        }

    def get_library_icon(self) -> str:
        return "mdi-book-open-page-variant"

    def get_item_icon(self) -> str:
        return "mdi-book"

    def get_play_button_icon(self) -> str:
        return "mdi-book-open-variant"

    def get_play_button_label(self) -> str:
        return "common.read"

    def get_metadata_provider(self) -> str | None:
        return "openlibrary"

    # ------------------------------------------------------------------
    # Probing
    # ------------------------------------------------------------------

    async def probe_media_file(self, file_path: str) -> dict[str, Any]:
        """Extract metadata from book file."""
        p = Path(file_path)
        ext = p.suffix.lower()
        result: dict[str, Any] = {
            "file_path": file_path,
            "format": ext.lstrip("."),
            "file_size": p.stat().st_size if p.exists() else 0,
        }

        if ext in AUDIOBOOK_EXTENSIONS:
            result["is_audiobook"] = True
            # ffprobe for audio metadata — run as an async subprocess so the
            # (up to 30s) probe never blocks the event loop during a scan.
            try:

                proc = await asyncio.create_subprocess_exec(
                    "ffprobe", "-v", "quiet",
                    "-print_format", "json",
                    "-show_format", "-show_streams",
                    file_path,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
                except TimeoutError:
                    proc.kill()
                    await proc.communicate()
                    raise
                if proc.returncode == 0:
                    data = json.loads(stdout.decode("utf-8", errors="replace"))
                    fmt = data.get("format", {})
                    result["duration"] = float(fmt.get("duration", 0))
                    result["bitrate"] = int(fmt.get("bit_rate", 0))
                    result["codec"] = fmt.get("format_name", "")
                    tags = fmt.get("tags", {})
                    if tags.get("title"):
                        result["title"] = tags["title"]
                    if tags.get("artist") or tags.get("author"):
                        result["author"] = tags.get("artist") or tags.get("author")
            except Exception as e:
                logger.debug("ffprobe failed for %s: %s", file_path, e)

        elif ext == ".epub":
            result["is_audiobook"] = False
            try:
                result.update(await asyncio.to_thread(_epub_metadata, p))
            except Exception as e:
                logger.debug("EPUB metadata extraction failed for %s: %s", file_path, e)

        else:
            result["is_audiobook"] = False

        return result
