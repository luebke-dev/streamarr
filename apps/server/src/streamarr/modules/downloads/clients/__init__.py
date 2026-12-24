"""Built-in downloader clients."""

from streamarr.modules.downloads.clients.torrent_downloader import TorrentDownloader
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader

__all__ = ["TorrentDownloader", "UsenetDownloader"]
