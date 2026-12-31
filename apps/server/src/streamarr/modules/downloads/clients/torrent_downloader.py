from typing import Any

from streamarr.modules.downloads.clients.base import HttpDownloader


class TorrentDownloader(HttpDownloader):
    """BitTorrent downloader plugin using the torrent-downloader HTTP API.

    The ``url`` parameter passed to :meth:`add_by_url` is expected to be a
    magnet URI (e.g. ``magnet:?xt=urn:btih:...``) or a torrent file URL.
    """

    mount = "torrent"
    statuses = {
        **HttpDownloader.statuses,
        "seeding": "Seeding",
    }

    async def add_by_url(self, url: str, **kwargs) -> dict[str, Any]:
        """Queue a torrent for download.

        Args:
            url: Magnet URI or HTTP URL to a .torrent file.
        """
        if url.startswith("magnet:"):
            payload = {"magnet_uri": url}
        else:
            payload = {"torrent_url": url}

        if "name" in kwargs:
            payload["name"] = kwargs["name"]
        data = await self._create_job(payload, kwargs)
        return {
            "job_id": data.get("id"),
            "info_hash": data.get("info_hash"),
            "status": data.get("status"),
        }

    def _download(self, job: dict[str, Any]) -> dict[str, Any]:
        row = super()._download(job)
        path = job.get("destination")
        row["path"] = self._map_path(path) if path else path
        for key in (
            "download_speed",
            "upload_speed",
            "peers_connected",
            "seeds_connected",
        ):
            row[key] = job.get(key, 0)
        row["speed_bps"] = row["download_speed"]
        return row


PLUGIN_CLASS = TorrentDownloader
