"""Library-specific parental controls, separate from account sign-in hours."""

from __future__ import annotations

import re
from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

REQUEST_RIGHTS = ("request_access", "request_time", "request_outside_hours")
PARTY_RIGHTS = ("party_join", "party_create", "party_control")
ACCOUNT_SWITCHES = (
    REQUEST_RIGHTS + PARTY_RIGHTS + ("game_launchers_enabled", "remote_access_enabled")
)
LibraryKey = Literal["movies", "series", "music", "games", "books"]
AgeLimit = Annotated[int, Field(ge=0, le=21, strict=True)]
Day = Annotated[int, Field(ge=0, le=6, strict=True)]
Clock = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
Period = Literal["day", "week", "month", "rolling"]
MAX_ROLLING_MINUTES = 31 * 24 * 60


class RuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TimeWindow(RuleModel):
    """Monday = 0. A window that crosses midnight starts on the selected days."""

    days: list[Day] = Field(min_length=1, max_length=7)
    start: Clock
    end: str = Field(pattern=r"^((?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00)$")

    @model_validator(mode="after")
    def check_range(self) -> Self:
        if self.start == self.end or len(set(self.days)) != len(self.days):
            raise ValueError("Choose distinct weekdays and a non-empty time window")
        return self


class UsageBudget(RuleModel):
    period: Period
    minutes: int = Field(ge=1, le=MAX_ROLLING_MINUTES, strict=True)
    period_minutes: int | None = Field(
        default=None, ge=2, le=MAX_ROLLING_MINUTES, strict=True
    )

    @model_validator(mode="after")
    def check_period(self) -> Self:
        if (self.period == "rolling") != (self.period_minutes is not None):
            raise ValueError("Only rolling budgets need a period in minutes")
        length = (
            self.period_minutes
            or {"day": 1440, "week": 10080, "month": MAX_ROLLING_MINUTES}[self.period]
        )
        if self.minutes > length:
            raise ValueError("The budget cannot be longer than its period")
        return self


class LibraryTime(RuleModel):
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    windows: list[TimeWindow] = Field(default_factory=list, max_length=28)
    budgets: list[UsageBudget] = Field(default_factory=list, max_length=8)

    @field_validator("timezone")
    @classmethod
    def validate_zone(cls, name: str) -> str:
        if not re.fullmatch(r"[a-zA-Z0-9_+\-/]+", name):
            raise ValueError("Expected an IANA time zone")
        try:
            ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Unknown IANA time zone") from exc
        return name

    @model_validator(mode="after")
    def check_periods(self) -> Self:
        periods = {(b.period, b.period_minutes) for b in self.budgets}
        if len(periods) != len(self.budgets):
            raise ValueError("Use one budget per period")
        return self


class LibraryRule(RuleModel):
    # None inherits group times. An explicitly empty time overrides them.
    time: LibraryTime | None = None
    # null inherits. An explicitly empty selection offers no platform.
    platforms: list[str] | None = Field(default=None, max_length=256)

    @field_validator("platforms")
    @classmethod
    def validate_platforms(cls, values: list[str] | None) -> list[str] | None:
        from streamarr.modules.gaming.services.game_platforms import SUPPORTED_PLATFORMS

        if values is None:
            return None
        if not set(values) <= SUPPORTED_PLATFORMS:
            raise ValueError("Choose supported game platforms")
        return sorted(set(values))

    show_restricted: bool | None = Field(default=None, strict=True)
    only_allowed: bool = Field(default=False, strict=True)
    allow: list[str] = Field(default_factory=list, max_length=1000)
    block: list[str] = Field(default_factory=list, max_length=1000)

    @field_validator("allow", "block")
    @classmethod
    def canonical_ids(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(str(UUID(v)) for v in values))

    @model_validator(mode="after")
    def unambiguous(self) -> Self:
        if set(self.allow).intersection(self.block):
            raise ValueError("Choose one decision per title")
        return self


LibraryRules = dict[LibraryKey, LibraryRule]


class UserAccessSchedule(BaseModel):
    """Allowed access window for a day of week."""

    day_of_week: Literal[
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    ]
    start_hour: int = Field(0, ge=0, le=23)
    end_hour: int = Field(24, ge=1, le=24)


class AccountRules(BaseModel):
    """The same rules can be assigned to an account, a group or the server."""

    parental_max_age: AgeLimit | None = None
    library_rules: LibraryRules | None = None

    @field_validator("library_rules")
    @classmethod
    def games_only(cls, values: LibraryRules | None) -> LibraryRules | None:
        if values and any(
            key != "games" and rule.platforms is not None
            for key, rule in values.items()
        ):
            raise ValueError("Only games support platform restrictions")
        return values

    request_access: bool | None = None
    request_time: bool | None = None
    request_outside_hours: bool | None = None
    party_join: bool | None = None
    party_create: bool | None = None
    party_control: bool | None = None
    game_launchers_enabled: bool | None = None
    remote_access_enabled: bool | None = None
    access_schedules: list[UserAccessSchedule] | None = Field(
        default=None, max_length=168
    )


class RuleSource(RuleModel):
    """One active membership or a direct rule, never sent to non-admin clients."""

    group: str | None = None
    server: bool = False
    parental_max_age: AgeLimit | None = None
    rules: LibraryRules = Field(default_factory=dict)

    @property
    def individual(self) -> bool:
        return not self.server and self.group is None


class RemainingBudget(RuleModel):
    period: Period
    minutes: int
    period_minutes: int | None
    remaining_seconds: int
    resets_at: str | None


class TimeStatus(RuleModel):
    allowed: bool
    reason: Literal["outside_hours", "budget_exhausted"] | None = None
    remaining_seconds: int | None = None
    budgets: list[RemainingBudget] = Field(default_factory=list)
    window_remaining_seconds: int | None = None
    budget_remaining_seconds: int | None = None
    extra_seconds: int = 0
    extra_until: str | None = None
    window_until: str | None = None
    pending: list[str] = Field(default_factory=list)
    server_limits: list[str] = Field(default_factory=list)
