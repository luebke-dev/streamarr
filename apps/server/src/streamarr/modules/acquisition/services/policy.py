"""Policy shared by playback, release scoring, requests and the download worker."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from streamarr.modules.libraries.types.categories import (
    DOWNLOADABLE_CATEGORIES,
    plugin_key_for,
)
from streamarr.modules.settings.services.store import SettingsService

KEY = "automation.media_policy"


class Assignment(BaseModel):
    category: Literal["MOVIES", "SHOWS", "*"] = "*"
    contains: str = Field(max_length=100, min_length=1)
    tag: str = Field(max_length=60, min_length=1)
    profile: Literal["inherit", "standard", "favorites"] = "inherit"


class Quota(BaseModel):
    subject: UUID
    movies: int = Field(0, ge=0, le=10000)
    episodes: int = Field(0, ge=0, le=10000)


class Policy(BaseModel):
    quotas: list[Quota] = Field(default_factory=list, max_length=500)
    movie_limit: int = Field(0, ge=0, le=10000)
    show_limit: int = Field(0, ge=0, le=10000)
    days: int = Field(30, ge=1, le=365)
    approve_groups: list[UUID] = Field(default_factory=list)
    assignments: list[Assignment] = Field(default_factory=list, max_length=100)
    import_mode: Literal["register", "library", "hardlink"] = "register"


async def policy(db):
    settings = SettingsService(db)
    raw = await settings.get(KEY, {})
    return Policy.model_validate(raw if isinstance(raw, dict) else {})


def category(item):
    return plugin_key_for(item.media_type)


def _instant_key(category: str) -> str:
    return f"plugin.{category.lower()}.enable_on_demand_downloads"


async def instant(db, item):
    key = category(item)
    return (
        not key or await SettingsService(db).get(_instant_key(key), True) is not False
    )


async def instant_categories(db):
    """The same on-demand policy as playback, read in one batch for mixed rows."""
    keys = {_instant_key(category): category for category in DOWNLOADABLE_CATEGORIES}
    settings = await SettingsService(db).get_many(list(keys), default=True)
    return {
        category for key, category in keys.items() if settings.get(key) is not False
    }


def assignment(item, rules):
    tags = []
    profile = "inherit"
    data = item.extra_data if isinstance(item.extra_data, dict) else {}
    text = " ".join(
        map(
            str,
            [
                item.title,
                item.original_title,
                data.get("original_language"),
                data.get("genres"),
                data.get("studio"),
            ],
        )
    ).casefold()
    target = category(item)
    for rule in rules:
        if rule.category in ("*", target) and rule.contains.casefold() in text:
            tags.append(rule.tag)
            if rule.profile != "inherit":
                profile = rule.profile
    return tags, profile
