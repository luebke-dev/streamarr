import logging
from typing import Any

from streamarr.modules.indexers.clients.nab import NabIndexer

logger = logging.getLogger(__name__)


class Torznab(NabIndexer):
    link_type = "torrent"

    def __init__(self, *args, **kwargs):
        self._init_common(**kwargs)
        self.id = kwargs.get("id", "torznab")

    def get_name(self) -> str:
        return "Torznab"

    async def search_book(
        self,
        q: str | None = None,
        author: str | None = None,
        title: str | None = None,
        categories: str | None = None,
        **kwargs,
    ) -> list[dict[str, Any]]:
        """Search for book/audiobook releases using Torznab."""
        if not categories:
            categories = "7010,3030,7020"

        combined_q = q
        if not combined_q:
            parts = []
            if author:
                parts.append(author)
            if title:
                parts.append(title)
            combined_q = " ".join(parts) if parts else None

        params = {"q": combined_q, "cat": categories}

        try:
            results = await self._search("book", params)
            if results:
                return results
        except Exception as exc:
            logger.debug("Book search unavailable, falling back to general search (%s)", type(exc).__name__)

        return await self._search("search", params)


# Export plugin class for loader
PLUGIN_CLASS = Torznab
