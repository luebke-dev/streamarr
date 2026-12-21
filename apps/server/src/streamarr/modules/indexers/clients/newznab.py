import re
from typing import Any

from streamarr.modules.indexers.clients.nab import NabIndexer


class Newznab(NabIndexer):
    def __init__(self, *args, **kwargs):
        self._init_common(**kwargs)
        self.id = kwargs.get("id", "newznab")

    def get_name(self) -> str:
        return "Newznab"

    async def search_book(
        self,
        q: str | None = None,
        author: str | None = None,
        title: str | None = None,
        categories: str | None = None,
        **kwargs,
    ) -> list[dict[str, Any]]:
        """Search for book / audiobook releases via Newznab.

        We've seen indexers (e.g. Scenenzbs) silently ignore the ``q`` param
        on ``t=book`` and return their entire eBook latest-feed (~250 rows
        of unrelated authors), which then floods the matcher. Prefer the
        plain ``t=search`` endpoint with the query and category filter —
        Newznab guarantees query matching there. ``t=book`` only runs as a
        fallback when ``t=search`` returns nothing.

        Categories: 7010=ebooks, 3030=audiobooks, 7020=comics.
        """
        if not categories:
            categories = "7010,3030,7020"

        combined_q = q
        if not combined_q:
            parts = [p for p in (author, title) if p]
            combined_q = " ".join(parts) if parts else None

        params = {"q": combined_q, "cat": categories}

        results = await self._search("search", params)
        if results:
            return results

        words = re.findall(r"\w+", (title or combined_q or "").casefold().replace("_", " "))
        terms = {word for word in words if len(word) >= 4} or set(words)
        # A misspelled author or a different article in the release name
        # can defeat exact search. Keep the distinctive title words in order.
        shorter = " ".join(w for w in words if w in terms)
        if title and len(terms) >= 2 and shorter != (combined_q or "").casefold():
            results = await self._search("search", {**params, "q": shorter})
            if results:
                return results

        # Some indexers ignore q for t=book and send their entire latest feed.
        results = await self._search("book", params)
        if not terms:
            return results
        return [
            row for row in results
            if terms.issubset(re.findall(r"\w+", (row.get("title") or "").casefold().replace("_", " ")))
        ]

    async def search_game(
        self,
        q: str | None = None,
        categories: str | None = None,
        **kwargs,
    ) -> list[dict[str, Any]]:
        """Search for game releases using Newznab general search.

        Newznab has no native t=game function, so we use t=search with
        PC game categories. Default: 4050 (PC Games), 1010-1110 (Console).
        """
        if not categories:
            categories = "4050,1010,1035,1080,1100,1110,1040,1050,1090"

        params = {
            "q": q,
            "cat": categories,
        }
        return await self._search("search", params)



# Export plugin class for loader
PLUGIN_CLASS = Newznab
