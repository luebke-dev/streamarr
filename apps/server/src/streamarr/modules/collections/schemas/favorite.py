import uuid
from datetime import datetime

from pydantic import BaseModel


class FavoriteStatusResponse(BaseModel):
    is_favorited: bool
    # True when the favorited root is monitored (auto-download/upgrade on).
    monitored: bool = False


class FavoriteListItem(BaseModel):
    guid: uuid.UUID
    media_item_guid: uuid.UUID
    title: str
    media_type: str
    release_date: datetime | None = None
    poster_url: str | None = None
    content_rating: str | None = None
    min_age: int | None = None
    updated_at: datetime | None = None


class FavoriteListResponse(BaseModel):
    items: list[FavoriteListItem]
    total: int
