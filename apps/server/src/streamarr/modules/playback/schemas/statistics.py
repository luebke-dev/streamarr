"""One user, administrator and server report contract."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

Library = Literal["movies", "shows", "music", "games", "books", "audiobooks"]


class StatisticsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int | None = Field(default=None, ge=1, le=366)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    library: Library | None = None

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Unknown time zone") from exc
        return value


ReportParams = Annotated[StatisticsQuery, Query()]


class Totals(BaseModel):
    plays: int = 0
    seconds: int = 0


class Breakdown(Totals):
    libraries: dict[Library, Totals]


class Daily(Breakdown):
    date: date


class Ranked(Totals):
    guid: UUID
    name: str
    library: Library | None = None
    viewers: int = 0


class RankedAccount(Breakdown):
    guid: UUID
    name: str


class Duration(BaseModel):
    seconds: int
    library_seconds: dict[Library, int]


class Distribution(Duration):
    value: str


class Delivery(Duration):
    connection: str
    dimensions: dict[str, list[Distribution]]


class PlaybackReport(Breakdown):
    timezone: str
    titles: int
    active_days: int
    completed: int
    measured_plays: int
    peak: int
    timeline: list[Daily]
    activity: list[list[int]]
    activity_by_library: dict[Library, list[list[int]]]
    seconds_by_library: dict[Library, list[list[int]]]
    popular: list[Ranked]
    longest: list[Ranked]
    delivery: list[Delivery]
    users: int | None = None
    top_users: list[RankedAccount] | None = None
