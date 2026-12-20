"""HTTP transport for public HTML list sources."""

import httpx

from streamarr.infrastructure.http.http import make_async_client
from streamarr.modules.metadata.providers.list_sources.base import (
    ListSource,
    ListSourceError,
)
from streamarr.shared.retry import http_with_retries


class HtmlListSource(ListSource):
    BASE_URL: str
    display_name: str

    _USER_AGENT = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )

    def __init__(self, *, client: httpx.AsyncClient | None = None) -> None:
        self.client = client or make_async_client(base_url=self.BASE_URL)
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def _get_html(self, path: str) -> str:
        async def do_request() -> httpx.Response:
            return await self.client.get(
                f"{self.BASE_URL}{path}",
                headers={
                    "User-Agent": self._USER_AGENT,
                    "Accept-Language": "en-US,en;q=0.5",
                    "Accept": "text/html",
                },
            )

        response = await http_with_retries(
            do_request, max_retries=4, base_delay=2.0, log_label=self.slug
        )
        if response is None:
            raise ListSourceError(
                f"{self.display_name} request exhausted retries: {path}"
            )
        if response.status_code == 404:
            raise ListSourceError(f"{self.display_name} {path} not found")
        if response.status_code >= 400:
            raise ListSourceError(
                f"{self.display_name} {path} returned {response.status_code}"
            )
        return response.text
