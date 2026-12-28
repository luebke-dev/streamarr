"""Pydantic schemas for the overlay-template admin API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from streamarr.modules.artwork.models.overlay import OverlayMediaScope, OverlayTarget
from streamarr.shared.schemas import BaseSchema

PreviewMode = Literal["off", "still", "live"]
PreviewSurface = Literal["card", "hero"]
HeroRate = Literal[6, 12, 15, 24, 30]


class LivePreviewSettings(BaseModel, extra="forbid", strict=True):
    """Signed game limits and video scene choices share the same library switch."""

    card: PreviewMode = "live"
    hero: PreviewMode = "live"
    parked: PreviewMode = "live"
    link: PreviewMode = "live"
    card_fps: Literal[1, 3, 6] = 6
    hero_fps: HeroRate = 30
    link_fps: HeroRate = 12
    hero_width: Literal[1280, 1920, 2560] = 2560
    interval_seconds: Literal[10, 20, 30, 60] = 10

    def mode(
        self, surface: PreviewSurface, *, link: bool, parked: bool = False
    ) -> PreviewMode:
        limits = [self.card if surface == "card" else self.hero]
        if link:
            limits.append(self.link)
        if parked:
            limits.append(self.parked)
        if "off" in limits:
            return "off"
        return "still" if "still" in limits else "live"

    def views(self, *, link: bool, parked: bool = False) -> dict[str, PreviewMode]:
        return {
            "card": self.mode("card", link=link, parked=parked),
            "hero": self.mode("hero", link=link, parked=parked),
        }

    def scenes(self, *, link: bool) -> dict:
        return {**self.views(link=link), "interval": self.interval_seconds}

    def game_limits(self, *, link: bool) -> dict:
        def limit(surface: PreviewSurface, rate: int) -> int | None:
            match self.mode(surface, link=link):
                case "off":
                    return None
                case "still":
                    return 0
                case _:
                    return min(self.link_fps, rate) if link else rate

        return {
            "card": limit("card", self.card_fps),
            "hero": limit("hero", self.hero_fps),
            "width": self.hero_width,
            "parked": self.parked,
            "via_link": link,
        }


class _OverlayTemplateCommon(BaseSchema):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    media_scope: OverlayMediaScope = OverlayMediaScope.BOTH
    target: OverlayTarget = OverlayTarget.POSTER
    condition: dict[str, Any] | None = None
    elements: list[dict[str, Any]] = Field(default_factory=list)
    z_order: int = 0
    enabled: bool = True


class OverlayTemplateCreate(_OverlayTemplateCommon):
    pass


class OverlayTemplateUpdate(BaseSchema):
    preview: LivePreviewSettings | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    media_scope: OverlayMediaScope | None = None
    target: OverlayTarget | None = None
    condition: dict[str, Any] | None = None
    elements: list[dict[str, Any]] | None = None
    z_order: int | None = None
    enabled: bool | None = None


class OverlayTemplateRead(_OverlayTemplateCommon):
    preview: LivePreviewSettings | None = None
    badge: str | None = None
    continue_card: bool = False
    guid: uuid.UUID
    version: int
    is_system: bool
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def preview_defaults(self) -> Self:
        if self.badge == "live_preview" and self.preview is None:
            self.preview = LivePreviewSettings()
        return self


class OverlayApplyResponse(BaseSchema):
    """Response of a single-item apply / preview request."""

    media_guid: uuid.UUID
    target: OverlayTarget
    rendered: bool
    output_path: str | None = None
    source_hash: str | None = None
    templates_evaluated: int = 0
    templates_applied: int = 0
    skipped_reason: str | None = None


class BulkRerenderResponse(BaseSchema):
    template_guid: uuid.UUID
    enqueued: int
