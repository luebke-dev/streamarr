"""One full-text catalog for all active library types."""

import asyncio
import logging
import os
import socket
from itertools import batched
from typing import Any
from uuid import UUID

from elasticsearch import AsyncElasticsearch
from elasticsearch.exceptions import BadRequestError, NotFoundError

from streamarr.core.config import settings
from streamarr.infrastructure.search.catalog import (
    CATALOG_MAPPING,
    INDEX_BATCH_SIZE,
    catalog_document,
    catalog_kinds,
)
from streamarr.modules.media.models.media import (
    INDEXED_MEDIA_TYPES,
    MediaItem,
    MediaType,
)
from streamarr.modules.search.schemas.search import SearchRequest, SearchType

logger = logging.getLogger(__name__)

# Count groups with more than one matching document inside Elasticsearch.
# Avoid sending the buckets over the wire or building an unbounded result.
_GROUP_LIMIT = 10_000
_GROUP_COUNTS = {
    "duplicates": {
        "terms": {"field": "group_id", "min_doc_count": 2, "size": _GROUP_LIMIT}
    },
    "repeats": {"stats_bucket": {"buckets_path": "duplicates>_count"}},
    "groups": {"cardinality": {"field": "group_id", "precision_threshold": 40000}},
}


def _result_count(response: Any) -> int:
    total = response["hits"]["total"]["value"]
    stats = response.get("aggregations", {})
    repeats = stats.get("repeats")
    if (
        repeats
        and repeats["count"] < _GROUP_LIMIT
        and not stats.get("duplicates", {}).get("doc_count_error_upper_bound")
    ):
        # A group of N matching documents contributes N-1 extra hits.
        return total - int(repeats["sum"]) + repeats["count"]
    return stats.get("groups", {}).get("value", total)


class ElasticsearchService:
    """Service wrapping Elasticsearch operations."""

    def __init__(self):
        self.client: AsyncElasticsearch | None = None
        self.index_prefix = settings.elasticsearch.index_prefix

    async def initialize(self) -> None:
        """Enable search only after the mapping exists. SQL stays available on failure."""
        if self.client is not None:
            return
        if (
            os.getenv("STREAMARR_COMPOSE")
            and settings.elasticsearch.host == "elasticsearch"
        ):
            try:
                await asyncio.get_running_loop().getaddrinfo(
                    "elasticsearch", settings.elasticsearch.port
                )
            except socket.gaierror:
                logger.info("Search profile absent, using PostgreSQL")
                return
        client: AsyncElasticsearch | None = None
        try:
            client = AsyncElasticsearch(
                hosts=[
                    f"http://{settings.elasticsearch.host}:{settings.elasticsearch.port}"
                ],
                verify_certs=settings.elasticsearch.verify_certs,
                request_timeout=settings.elasticsearch.timeout,
                max_retries=settings.elasticsearch.max_retries,
            )

            if not await client.ping():
                logger.warning("Elasticsearch did not respond, using PostgreSQL")
                return
            await self._ensure_catalog(client)
            if self.client is None:
                self.client = client
                logger.info("Elasticsearch catalog ready")
        except Exception as exc:
            logger.warning(
                "Search catalog unavailable (%s), using PostgreSQL", type(exc).__name__
            )
        finally:
            if client is not None and client is not self.client:
                try:
                    await client.close()
                except Exception as exc:
                    logger.debug("Search client close failed (%s)", type(exc).__name__)

    async def close(self) -> None:
        client, self.client = self.client, None
        if client is not None:
            await client.close()

    @property
    def catalog_index(self) -> str:
        # Keep the old per-library mappings intact during an upgrade or rollback.
        return f"{self.index_prefix}_catalog_v1"

    async def _ensure_catalog(self, client: AsyncElasticsearch) -> None:
        if await client.indices.exists(index=self.catalog_index):
            return
        try:
            await client.indices.create(index=self.catalog_index, body=CATALOG_MAPPING)
        except BadRequestError as exc:
            # A second API or worker process may have created it after our check.
            if exc.error != "resource_already_exists_exception":
                raise

    async def index_media_item(self, item: MediaItem) -> bool:
        if self.client is None or item.media_type not in INDEXED_MEDIA_TYPES:
            return False
        try:
            await self.client.index(
                index=self.catalog_index, id=str(item.guid), body=catalog_document(item)
            )
            return True
        except Exception:
            logger.exception("Failed to index item %s", item.guid)
            return False

    async def delete_media_item(self, item_guid: UUID, media_type: Any) -> bool:
        if self.client is None or media_type not in INDEXED_MEDIA_TYPES:
            return False
        try:
            await self.client.delete(index=self.catalog_index, id=str(item_guid))
        except NotFoundError:
            return True
        except Exception:
            logger.exception("Failed to delete indexed item %s", item_guid)
            return False
        return True

    async def bulk_index(self, items: list[MediaItem]) -> dict[str, int]:
        if not self.client or not items:
            return {"success": 0, "failed": 0}
        success = 0
        for batch in batched(items, INDEX_BATCH_SIZE, strict=False):
            actions: list[Any] = []
            for item in batch:
                if item.media_type in INDEXED_MEDIA_TYPES:
                    actions.append(
                        {"index": {"_index": self.catalog_index, "_id": str(item.guid)}}
                    )
                    actions.append(catalog_document(item))
            if not actions:
                continue
            try:
                response = await self.client.bulk(operations=actions)
                success += sum(
                    row.get("index", {}).get("status") in (200, 201)
                    for row in response["items"][: len(batch)]
                )
            except Exception:
                logger.exception(
                    "Failed to index a batch of %d catalog items", len(batch)
                )
        failed = len(items) - success
        if failed:
            logger.warning("%d of %d catalog items failed indexing", failed, len(items))
        return {"success": success, "failed": failed}

    @staticmethod
    def _filters(request: SearchRequest, kinds: tuple[MediaType, ...]) -> list[dict]:
        clauses: list[dict] = [
            {"terms": {"media_type": [kind.value for kind in kinds]}}
        ]
        if request.genres:
            clauses.append({"terms": {"genres": request.genres}})
        dates = {}
        if request.year_from:
            dates["gte"] = f"{request.year_from}-01-01"
        if request.year_to:
            dates["lte"] = f"{request.year_to}-12-31"
        if dates:
            clauses.append({"range": {"release_date": dates}})
        return clauses

    @staticmethod
    def _text_query(request: SearchRequest) -> dict:
        if not request.query:
            return {"match_all": {}}
        fields = [
            f"title^{request.boost_title}",
            f"original_title^{request.boost_original_title}",
            f"tagline^{request.boost_tagline}",
            f"description^{request.boost_description}",
            "context",
        ]
        match: dict[str, Any] = {"query": request.query, "fields": fields}
        if request.fuzzy:
            match["fuzziness"] = "AUTO"
        return {
            "bool": {
                "should": [
                    {"match_phrase": {"title": {"query": request.query, "boost": 4}}},
                    {"multi_match": match},
                ],
                "minimum_should_match": 1,
            }
        }

    @staticmethod
    def _sort(request: SearchRequest) -> list:
        by = request.sort_by.value
        if by == "first_air_date":
            by = "release_date"
        return [
            {by: {"order": request.sort_order.value}},
            {"id": {"order": "asc"}},
        ]

    @staticmethod
    def _page(
        request: SearchRequest, hits: list, total: int, took: int = 0
    ) -> dict[str, Any]:
        return {
            "hits": hits,
            "total": total,
            "page": request.page,
            "per_page": request.per_page,
            "total_pages": (total + request.per_page - 1) // request.per_page,
            "query": request.query,
            "search_type": request.search_type,
            "took": took,
        }

    async def search_all(
        self,
        request: SearchRequest,
        *,
        allowed_libraries: list[str] | None = None,
    ) -> dict[str, Any]:
        """Get ordered catalog candidates. Filter before counting and paginating."""
        if not self.client:
            return self._page(request, [], 0)
        kinds = catalog_kinds(request, allowed_libraries)
        if not kinds:
            return self._page(request, [], 0)
        grouped = (
            not request.media_type and request.search_type == SearchType.ALL
        ) or kinds == (MediaType.GAMES,)
        body: dict[str, Any] = {
            "query": {
                "bool": {
                    "must": [self._text_query(request)],
                    "filter": self._filters(request, kinds),
                }
            },
            "from": (request.page - 1) * request.per_page,
            "size": request.per_page,
            "sort": self._sort(request),
            "track_total_hits": True,
            "_source": ["id", "group_id", "type", "media_type"],
        }
        if grouped:
            body["collapse"] = {"field": "group_id"}
            body["aggs"] = _GROUP_COUNTS
        try:
            response = await self.client.search(
                index=self.catalog_index,
                body=body,
                filter_path=[
                    "hits",
                    "took",
                    "aggregations.repeats",
                    "aggregations.groups",
                    "aggregations.duplicates.doc_count_error_upper_bound",
                ],
            )
        except Exception:
            logger.exception("Search catalog unavailable")
            return self._page(request, [], 0)
        total = _result_count(response)
        hits = []
        for hit in response["hits"]["hits"]:
            data = hit["_source"].copy()
            if "id" in data:
                data["guid"] = (data.get("group_id") if grouped else None) or data["id"]
            data["score"] = hit.get("_score") or 0
            if "highlight" in hit:
                data["highlight"] = hit["highlight"]
            hits.append(data)
        return self._page(request, hits, total, response.get("took", 0))


elasticsearch_service = ElasticsearchService()
