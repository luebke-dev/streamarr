"""Shared utility functions for API endpoints."""

from collections.abc import Iterable
from pathlib import Path

from fastapi import HTTPException, Request


def get_user_locale(request: Request) -> str:
    """
    Get the user's preferred locale from Accept-Language header.

    Parses the Accept-Language header and returns a normalized locale string.
    Format: "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7"

    Args:
        request: FastAPI request object

    Returns:
        Locale string (e.g., 'de-DE', 'en-US')
    """
    accept_language = request.headers.get("accept-language", "")
    if accept_language:
        languages = accept_language.split(",")
        if languages:
            primary_lang = languages[0].split(";")[0].strip()
            if primary_lang == "de" or primary_lang.startswith("de-"):
                return "de-DE"
            elif primary_lang == "en" or primary_lang.startswith("en-"):
                return "en-US"
            elif "-" in primary_lang:
                return primary_lang
    return "en-US"


def resolve_media_path(
    raw_path: str, roots: Iterable[Path], *, require_file: bool
) -> Path:
    """Resolve symlinks before enforcing the caller's media roots."""
    candidate = Path(raw_path).resolve()
    exists = candidate.is_file() if require_file else candidate.exists()
    if exists:
        for root in roots:
            try:
                if candidate.is_relative_to(root.resolve()):
                    return candidate
            except FileNotFoundError:
                continue
    raise HTTPException(status_code=404, detail="File not found")
