"""Contract for metadata providers that can supply new music recordings."""

from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class NewRecording:
    recording_id: str
    title: str
    first_release_date: date
    album_id: str
    edition_id: str | None = None


class RecordingProvider(Protocol):
    artist_key: str
    recording_key: str

    def artist_id(self, value: object) -> str | None: ...

    async def new_recordings(
        self, artist: str, start: date, end: date
    ) -> list[NewRecording]: ...

    async def catalog_recording(
        self, db: AsyncSession, artist: str, recording: NewRecording
    ) -> UUID | None:
        """Return None for a mismatch, raise ConnectionError on interrupted lookups.

        Never enqueue downloads while resolving a recording.
        """
        ...

    async def close(self) -> None: ...
