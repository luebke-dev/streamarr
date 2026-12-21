"""Short-lived cache for public catalog responses, never account or playback data."""

import hashlib
import json
from typing import Any

from cachetools import TTLCache


class CatalogCache:
    def __init__(self, *, max_bytes: int = 8 * 1024 * 1024, seconds: int = 3600):
        # Keep a size limit even if an artist has thousands of credits. Include
        # a fixed allowance for each entry so tiny objects are bounded too.
        self._data: TTLCache[bytes, bytes] = TTLCache(
            maxsize=max_bytes, ttl=seconds, getsizeof=lambda raw: len(raw) + 512
        )

    @staticmethod
    def key(endpoint: str, params: dict | None) -> bytes:
        return hashlib.sha256(
            json.dumps([endpoint, params or {}], sort_keys=True).encode()
        ).digest()

    def get(self, key: bytes) -> dict[str, Any] | None:
        raw = self._data.get(key)
        return json.loads(raw) if raw else None

    def put(self, key: bytes, data: dict[str, Any]) -> None:
        if not data or "error" in data:
            return
        encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        if self._data.getsizeof(encoded) <= self._data.maxsize:
            self._data[key] = encoded

    def clear(self) -> None:
        self._data.clear()
