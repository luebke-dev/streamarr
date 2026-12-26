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


class Daily(Totals):
    date: date


class Ranked(Totals):
    guid: UUID
    name: str
    library: Library | None = None
    viewers: int = 0


class Distribution(BaseModel):
    value: str
    seconds: int


class Delivery(BaseModel):
    connection: str
    seconds: int
    dimensions: dict[str, list[Distribution]]


class PlaybackReport(Totals):
    timezone: str
    titles: int
    active_days: int
    completed: int
    measured_plays: int
    peak: int
    timeline: list[Daily]
    activity: list[list[int]]
    libraries: dict[Library, Totals]
    popular: list[Ranked]
    delivery: list[Delivery]
    users: int | None = None
    top_users: list[Ranked] | None = None
