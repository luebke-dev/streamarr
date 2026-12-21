---
description: Configure Streamarr Usenet and Torrent services, enter NNTP credentials, connect external clients and check imports and download progress.
---

# Downloaders

An [indexer](indexers.md) finds releases. A downloader transfers the selected files. You can scan and play your own library without configuring either.

## The built-in downloader services

Enable the `usenet` or `torrent` [Compose profile](../getting-started/installation.md#optional-services) before opening the **Extensions** step of setup. Use both profiles if you want both protocols. Use **Check again** after a service starts.

| Service | Address inside the standard Compose network | Accepts |
| --- | --- | --- |
| Streamarr Usenet | `http://usenet-downloader:3000` | NZB releases. Requires an NNTP provider. |
| Streamarr Torrent | `http://torrent-downloader:3000` | Torrent links and magnet URIs. |

The service addresses are for the server containers. Keep them private. You can use these services without SABnzbd or Deluge.

### Usenet provider

1. During setup, expand **Usenet provider (NNTP)** in **Extensions**.
2. Enter the NNTP host as a hostname, the provider’s port and TLS setting, your username and password, and the number of connections allowed by your plan.
3. Save and check the provider status. An indexer API key belongs on [Indexers](indexers.md). It cannot authenticate to the NNTP server.

After setup, the downloader editor manages the service URL. The NNTP form is currently part of setup. To change the provider later, use the administrator API on the same server.

| Operation | Purpose |
| --- | --- |
| `GET /api/downloaders/internal/usenet` | Read the host, port, TLS flag, username and connection count. The password is omitted. |
| `PUT /api/downloaders/internal/usenet` | Supply `host`, `port`, `tls`, `username` and `connections`. Supply `password` on first setup and when changing host, port, TLS or username. |

Use an authenticated, protected connection. A provider directory error means the API cannot access its configuration mount. In Compose, the API writes to `/run/streamarr-nntp` and the Usenet service reads that directory. Protect the backing directory when taking backups.

### Paths and callbacks

The default stack shares each completed-download folder with the server.

| Service | Service path | Server and worker path |
| --- | --- | --- |
| Usenet | `/downloads` | `/usenet-downloads` |
| Torrent | `/downloads` | `/torrent-downloads` |

The services send status callbacks to `/api/webhooks/usenet` and `/api/webhooks/torrent`. Standard Compose provisions the shared webhook secret. A custom deployment must supply the same secret to the API and downloader. Keep the ports and callbacks inside the service network.

## Managing downloaders

Open **Administration → Downloaders**. Check existing entries first. If a service is missing, choose **Add Downloader**, enter a label, select **Downloader Type** and fill in the fields for that type. Use the internal URL above for a built-in service.

External clients are optional. For SABnzbd use its base URL and API key. For Deluge use the Web UI URL and password. Use URLs that the API and worker can reach. A container's `localhost` points to that container. Make the finished files readable by the worker.

## Monitoring the download queue

**Dashboard → Active Downloads** shows transfers in progress. **Administration → Downloads** shows the queue and refreshes it regularly. Check the title, progress, speed and error before retrying.

- **Pause all** and **Resume all** affect the configured queue across clients.
- **Limit (KB/s)** sets a rate limit on clients that support it. Use `0` to remove the cap.
- For a single job, use the available actions on its row. Check what will happen to the files before removing a transfer.

## A completed download still will not play

1. Check that the selected [indexer categories](indexers.md) match the release and its protocol has a configured client.
2. For Usenet, check provider access, verification and extraction. A transfer can reach 100% before processing is complete.
3. Check the worker can read the finished file through its container path. Review webhook errors and [Tasks and Logs](monitoring.md).
4. Confirm the import matched the intended movie, episode, album or book. Review [import mode and recovery](acquisition.md#inspect-and-recover-files) before deleting the download copy.
