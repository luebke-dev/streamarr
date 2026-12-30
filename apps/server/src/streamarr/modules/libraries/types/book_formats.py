"""Book and audiobook filename rules used by the catalog, player and scanner."""

import re
from collections.abc import Iterable
from pathlib import Path

EBOOK_EXTENSIONS = {
    ".epub",
    ".pdf",
    ".mobi",
    ".azw",
    ".azw3",
    ".cbz",
    ".cbr",
    ".cb7",
    ".cbt",
    ".djvu",
    ".fb2",
    ".lit",
    ".txt",
}
AUDIOBOOK_EXTENSIONS = {
    ".m4b",
    ".m4a",
    ".mp3",
    ".aax",
    ".aa",
    ".flac",
    ".ogg",
    ".opus",
    ".wma",
    ".aac",
}
ALL_EXTENSIONS = EBOOK_EXTENSIONS | AUDIOBOOK_EXTENSIONS


def is_audiobook_file(path: Path | str) -> bool:
    return Path(path).suffix.lower() in AUDIOBOOK_EXTENSIONS


def is_audiobook(
    paths: Iterable[Path | str | None], metadata: dict | None = None
) -> bool:
    """Identify a book from the catalog even if only metadata is available."""
    if isinstance(metadata, dict) and (
        metadata.get("is_audiobook") is True
        or metadata.get("format") in ("audiobook", "mp3_audiobook")
    ):
        return True
    return any(is_audiobook_file(path) for path in paths if path)


def book_file_order(name: str):
    return [
        int(part) if part.isdigit() else part.casefold()
        for part in re.split(r"(\d+)", name)
    ]
