"""Downloader clients for Streamarr."""

from streamarr.modules.downloads.clients.base import DownloaderBase
from streamarr.modules.downloads.clients.deluge import Deluge
from streamarr.modules.downloads.clients.sabnzbd import Sabnzbd
from streamarr.modules.downloads.clients.spotdl import Spotdl
from streamarr.modules.downloads.clients.torrent_downloader import TorrentDownloader
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader

__all__ = [
    "DownloaderBase",
    "Deluge",
    "Sabnzbd",
    "Spotdl",
    "TorrentDownloader",
    "UsenetDownloader",
]
