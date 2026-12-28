"""Built-in downloader clients."""

from streamarr.modules.downloads.clients.torrent_downloader import TorrentDownloader
from streamarr.modules.downloads.clients.usenet_downloader import UsenetDownloader
from streamarr.modules.downloads.clients.ytdlp_downloader import YtdlpDownloader

__all__ = ["TorrentDownloader", "UsenetDownloader", "YtdlpDownloader"]
