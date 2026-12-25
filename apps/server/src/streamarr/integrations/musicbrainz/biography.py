"""Resolve a public artist's linked article without a name search."""

import asyncio
import re
from typing import Any

import httpx

from streamarr.modules.metadata.providers.response_cache import CatalogCache

_WIKIDATA = re.compile(r"https://(?:www\.)?wikidata\.org/wiki/(Q[1-9][0-9]{0,14})")
_LANGUAGE = re.compile(r"[a-z]{2,3}")


def linked_entity(artist: dict) -> str | None:
    """Only use one unambiguous active Wikidata relation. Never follow its URL."""
    ids = set()
    for link in artist.get("relations") or ():
        if (
            not isinstance(link, dict)
            or link.get("type") != "wikidata"
            or link.get("ended")
        ):
            continue
        url = link.get("url")
        resource = url.get("resource") if isinstance(url, dict) else None
        if isinstance(resource, str) and (match := _WIKIDATA.fullmatch(resource)):
            ids.add(match[1])
    return ids.pop() if len(ids) == 1 else None


def _article(data: dict, language: str, entity: str) -> dict[str, Any] | None:
    query = data.get("query")
    pages = query.get("pages") if isinstance(query, dict) else None
    if not isinstance(pages, list) or len(pages) != 1 or not isinstance(pages[0], dict):
        return None
    page = pages[0]
    props = page.get("pageprops")
    page_id = page.get("pageid")
    extract = page.get("extract")
    if (
        page.get("ns") != 0
        or not isinstance(page_id, int)
        or page_id <= 0
        or not isinstance(props, dict)
        or "disambiguation" in props
        or props.get("wikibase_item") != entity
        or not isinstance(extract, str)
        or not extract.strip()
    ):
        return None
    text = extract.strip().splitlines()[0].strip()
    if len(text) > 1000:
        text = text[:999].rsplit(" ", 1)[0].rstrip() + "…"
    return {"text": text, "language": language, "page_id": page_id}


async def artist_biography(
    client: httpx.AsyncClient,
    cache: CatalogCache,
    user_agent: str,
    entity: str,
    preferred_language: str,
    *,
    refresh: bool = False,
) -> dict[str, Any] | None:
    """Best effort. Limit the whole lookup, including English fallback."""
    if not re.fullmatch(r"Q[1-9][0-9]{0,14}", entity):
        return None
    locale = preferred_language.lower().replace("_", "-").split("-")[0]
    languages = (
        [locale, "en"] if locale != "en" and _LANGUAGE.fullmatch(locale) else ["en"]
    )
    key = cache.key("artist-biography", {"id": entity, "language": languages[0]})
    if not refresh and (cached := cache.get(key)):
        return cached

    async def query(host: str, **params: str) -> dict:
        response = await client.get(
            f"https://{host}/w/api.php",
            params={**params, "format": "json"},
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            timeout=3.0,
            follow_redirects=False,
        )
        response.raise_for_status()
        result = response.json()
        return result if isinstance(result, dict) else {}

    try:
        async with asyncio.timeout(5):
            data = await query(
                "www.wikidata.org",
                action="wbgetentities",
                ids=entity,
                props="sitelinks",
                sitefilter="|".join(lang + "wiki" for lang in languages),
            )
            entities = data.get("entities")
            record = entities.get(entity) if isinstance(entities, dict) else None
            if not isinstance(record, dict) or record.get("id") != entity:
                return None
            links = record.get("sitelinks")
            for lang in languages:
                link = links.get(lang + "wiki") if isinstance(links, dict) else None
                title = link.get("title") if isinstance(link, dict) else None
                if (
                    not isinstance(title, str)
                    or not title
                    or "|" in title
                    or len(title) > 255
                ):
                    continue
                page = await query(
                    f"{lang}.wikipedia.org",
                    action="query",
                    prop="extracts|pageprops",
                    ppprop="wikibase_item|disambiguation",
                    exintro="1",
                    explaintext="1",
                    exchars="1000",
                    titles=title,
                    formatversion="2",
                    redirects="1",
                )
                if bio := _article(page, lang, entity):
                    cache.put(key, bio)
                    return bio
    except (TimeoutError, httpx.HTTPError, ValueError):
        return None
    return None
