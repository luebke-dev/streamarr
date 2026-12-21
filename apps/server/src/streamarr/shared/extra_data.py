"""Handle metadata stored as a native JSON object or a serialized string."""

import json
from typing import Any


def load_extra_data(media_item: Any) -> dict[str, Any]:
    """Return ``media_item.extra_data`` as a dict (``{}`` if missing/invalid)."""
    return load_json_object(getattr(media_item, "extra_data", None))


def load_json_object(raw: Any) -> dict[str, Any]:
    """Accept only mappings, including when reading older cached probe data."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            return {}
    return raw if isinstance(raw, dict) else {}
