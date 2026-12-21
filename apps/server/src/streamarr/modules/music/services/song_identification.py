"""Song identification orchestration."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid as uuid_module
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select

from streamarr.modules.computing.services.computing import ComputingService
from streamarr.modules.media.models.media import MediaFile

logger = logging.getLogger(__name__)


class SongIdentificationService:
    def __init__(self, db) -> None:
        self.db = db

    async def identify_song(self, media_id: UUID, position: float) -> dict:
        file = await self._media_file(media_id)
        start, duration = self._segment(file.duration, position)
        sample_id = uuid_module.uuid4().hex
        tmp_path = f"/temp/shazam_{sample_id}.wav"
        async with ComputingService(self.db) as computing:
            await computing.analyze(
                file.file_path,
                "audio_sample",
                start=max(0, int(start)),
                duration=max(1, int(duration)),
                id=sample_id,
                timeout_seconds=60,
            )
        if not await asyncio.to_thread(os.path.isfile, tmp_path):
            await asyncio.to_thread(self._remove_tmp, tmp_path)
            logger.warning("Audio extraction failed")
            raise HTTPException(status_code=500, detail="Audio extraction failed")

        song = await self._identify_tmp(tmp_path)
        return (
            {"status": "identified", "song": song}
            if song
            else {
                "status": "no_match",
                "song": None,
            }
        )

    async def _media_file(self, media_id: UUID) -> MediaFile:
        result = await self.db.execute(
            select(MediaFile).where(MediaFile.media_item_guid == media_id)
        )
        file = result.scalars().first()
        if not file:
            raise HTTPException(
                status_code=404,
                detail="No file found for this media item",
            )
        return file

    @staticmethod
    def _segment(file_duration: float | None, position: float) -> tuple[float, float]:
        start = max(0, position - 7.5)
        duration = 15
        if file_duration and start + duration > file_duration:
            duration = max(5, file_duration - start)
        return start, duration

    async def _identify_tmp(self, tmp_path: str):
        try:
            from streamarr.integrations.shazam.provider import ShazamProvider

            return await ShazamProvider().identify(tmp_path)
        finally:
            await asyncio.to_thread(self._remove_tmp, tmp_path)

    @staticmethod
    def _remove_tmp(tmp_path: str) -> None:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
