"""Mount translation shared by queue polling and downloader webhooks."""

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# Single source of truth for translating a downloader's own output base path
# (as reported in the webhook ``path``) to the path the backend/worker sees
# for the same files. Keyed by downloader name -> (remote_prefix, local_prefix).
# Keying by name is required because two downloaders can write to the same
# in-container path (torrent and usenet-remote both use ``/downloads``) yet be
# mounted at different backend paths. Defaults mirror the bind-mounts in
# docker-compose.yml; override wholesale via the ``DOWNLOADER_MOUNT_MAP`` env
# var (JSON: ``{"<name>": ["<remote_prefix>", "<local_prefix>"], ...}``).
_DEFAULT_MOUNT_MAP: dict[str, tuple[str, str]] = {
    "torrent": ("/downloads", "/torrent-downloads"),
    "ytdlp": ("/downloads", "/ytdlp-downloads"),
    "usenet": ("/downloads", "/downloads"),
}


def _load_mount_map() -> dict[str, tuple[str, str]]:
    """Return the configured downloader mount map (env override or default)."""
    raw = os.environ.get("DOWNLOADER_MOUNT_MAP")
    if not raw:
        if os.environ.get("STREAMARR_COMPOSE"):
            return {**_DEFAULT_MOUNT_MAP, "usenet": ("/downloads", "/usenet-downloads")}
        return _DEFAULT_MOUNT_MAP
    try:
        parsed = json.loads(raw)
        return {str(k): (str(v[0]), str(v[1])) for k, v in parsed.items()}
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        logger.error("Invalid DOWNLOADER_MOUNT_MAP, falling back to defaults")
        return _DEFAULT_MOUNT_MAP


def map_download_path(downloader_name: str, remote_path: str) -> str:
    """Translate a downloader's output path to the backend mount path.

    The downloader reports its OWN output base path; this applies the single
    configurable remote->local mount translation for that downloader. An empty
    input resolves to the downloader's local base directory (so callers can use
    it as the "no explicit destination" fallback). Unknown downloaders or
    non-matching prefixes are returned unchanged.
    """
    pair = _load_mount_map().get(downloader_name)
    if not pair:
        return remote_path
    remote_prefix, local_prefix = pair
    if not remote_path:
        return local_prefix
    if remote_prefix and remote_path.startswith(remote_prefix):
        return local_prefix + remote_path[len(remote_prefix) :]
    return remote_path


def is_download_root(path: Path) -> bool:
    """A downloader inbox may contain unrelated packages."""
    return any(path == Path(local) for _, local in _load_mount_map().values() if local)


def is_within_allowed_roots(mapped_path: str) -> bool:
    """Return True iff ``mapped_path`` resolves inside a configured download root.

    The configured mount map's local prefixes are the only directories a
    downloader is ever expected to write into. Enforcing containment here means
    a caller who merely holds the shared webhook secret still can't point the
    importer at an arbitrary server-side directory (e.g. ``path=/etc``): unknown
    prefixes pass through :func:`map_download_path` unchanged and are rejected
    here. ``..`` segments are collapsed before the check so they can't escape.
    """
    if not mapped_path:
        return False
    roots = {local for _, local in _load_mount_map().values() if local}
    if not roots:
        return False
    norm = os.path.normpath(mapped_path)
    for root in roots:
        root_norm = os.path.normpath(root)
        if norm == root_norm or norm.startswith(root_norm + os.sep):
            return True
    return False
