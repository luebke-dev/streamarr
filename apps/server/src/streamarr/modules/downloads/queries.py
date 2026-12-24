"""Shared filters for live downloads. History keeps rows from retired clients."""

from sqlalchemy import func, select

from streamarr.modules.downloads.models.downloader import Downloader
from streamarr.modules.downloads.models.downloads import Download, DownloadStatus
from streamarr.modules.downloads.schemas.downloader import DOWNLOADER_TYPES

SUPPORTED_DOWNLOADER = func.lower(Downloader.type).in_(DOWNLOADER_TYPES)
SUPPORTED_DOWNLOAD = Download.downloader_id.in_(
    select(Downloader.guid).where(SUPPORTED_DOWNLOADER).correlate(None)
)
ACTIVE_DOWNLOAD = SUPPORTED_DOWNLOAD & Download.status.not_in(
    DownloadStatus.ACTIVE_EXCLUSIONS
)
