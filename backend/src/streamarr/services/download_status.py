"""Shared download status normalization helpers."""

from __future__ import annotations


def download_status_value(status: object | None) -> str | None:
    """Return a lower-case string value for raw strings or enum-like statuses."""
    if status is None:
        return None
    value = getattr(status, "value", status)
    normalized = str(value).strip().lower().replace(" ", "_")
    return normalized or None


def download_phase(status: object | None) -> str | None:
    """Map low-level downloader statuses to user-facing progress phases."""
    normalized = download_status_value(status)
    if normalized in {"failed", "retrying", "retrying_release"}:
        return "retrying_release"
    if normalized in {"completed", "importing", "imported"}:
        return "importing"
    if normalized in {"pending", "queued", "preparing", "downloading", "searching"}:
        return normalized
    return normalized


def poll_snapshot(rows: list[dict]) -> dict[str, dict]:
    """History wins when the same job also appears in the queue."""
    items: dict[str, dict] = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        key, status = item.get("external_id"), item.get("status")
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(status, str)
            or not status
        ):
            continue
        normalized = download_status_value(status)
        if normalized == "imported":
            # Only Streamarr's own import can set this state.
            continue
        if normalized in ("completed", "failed"):
            items[key] = {**item, "status": normalized.capitalize()}
        elif key not in items:
            items[key] = item
    return items
