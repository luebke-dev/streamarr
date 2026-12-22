---
description: Configure Streamarr Usenet and Torrent services, enter NNTP credentials, connect external clients and check imports and download progress.
---

# Downloaders

An [indexer](indexers.md) finds releases. A downloader transfers the selected files. You can scan and play your own library without configuring either.

## The built-in downloader services

The [Compose installation](../getting-started/installation.md#included-services) starts both services on its private network. **Administration → Downloaders** and the **Extensions** step during setup show discovered and configured downloaders in one list. A configured client replaces the matching suggestion. Another client of the same type at a different address has its own entry.

Use the refresh button to check availability. Select **Use service** to review and save a detected client. For a service you already use, open its actions menu to edit or remove it. Search and sorting appear for lists of four or more downloaders.

| Service | Address inside the standard Compose network | Accepts |
| --- | --- | --- |
| Streamarr Usenet | `http://usenet-downloader:3000` | NZB releases. Requires an NNTP provider. |
| Streamarr Torrent | `http://torrent-downloader:3000` | Torrent links and magnet URIs. |

The service addresses are for the server containers. Keep them private. You can use these services without SABnzbd or Deluge.

### Usenet provider

1. In the **Streamarr Usenet** entry, expand **Usenet provider (NNTP)**. The client loads the provider settings when you open this form.
2. Enter the NNTP host as a hostname, the provider’s port and TLS setting, your username and password, and the number of connections allowed by your plan.
3. Under **Advanced settings**, choose the number of requests per connection and simultaneous downloads (1–16 each). Leave early extraction off if your archives need repair before extraction.
4. Save and check the provider status. An indexer API key belongs on [Indexers](indexers.md). It cannot authenticate to the NNTP server.

New jobs pick up these settings without a restart. Jobs in progress keep their current connection pool. Leave the password blank to keep it when changing limits. Enter a password when changing the host, port, TLS mode or username.

### Archive limits

The Usenet downloader checks RAR and ZIP contents before importing them, including direct unpack. Each job allows up to 4,096 entries, 512 GiB of extracted data and a 200-fold expansion. The most restrictive limit applies. Archive listings have an 8 MiB limit and a one-minute timeout. Extraction stops after one hour. Leave room for both the original volumes and the extracted files.

An incomplete direct unpack can be retried after download and repair. If a valid archive exceeds these limits, use a smaller release. A failed job never publishes a partially verified archive.

### Administrator API

| Operation | Purpose |
| --- | --- |
| `GET /api/downloaders/internal/usenet` | Read the host, port, TLS flag, username and connection count. The password is omitted. |
| `PUT /api/downloaders/internal/usenet` | Supply `host`, `port`, `tls`, `username` and `connections`. Optional fields are `pipeline_requests`, `max_concurrent_jobs` and `direct_unpack`. Supply `password` on first setup and when changing host, port, TLS or username. |

Use an authenticated, protected connection. A provider directory error means the API cannot access its configuration mount. In Compose, the API writes to `/run/streamarr-nntp` and the Usenet service reads that directory. Protect the backing directory when taking backups.

### Paths and callbacks

The default stack shares each completed-download folder with the server.

| Service | Service path | Server and worker path |
| --- | --- | --- |
| Usenet | `/downloads` | `/usenet-downloads` |
| Torrent | `/downloads` | `/torrent-downloads` |

**Update the API, worker and both downloaders together.** The API and worker sign job requests. The downloaders sign callbacks to `/api/webhooks/usenet` and `/api/webhooks/torrent`. Earlier clients and services cannot authenticate these requests. Running jobs and pending events stay in the per-service SQLite database.

Compose provisions the signing key automatically. For a custom deployment, use the same strong random value for `DOWNLOADER_WEBHOOK_SECRET` on the API and worker and `WEBHOOK_SECRET` on both downloaders. Only the operator can set `WEBHOOK_URL`. Callbacks always go directly to that address, including retries. Keep clocks synchronized within five minutes. Rotate the key across these services together if it may have been exposed.

Only `GET /api/health` is public. Keep job and callback traffic inside a trusted service network. Signatures protect integrity. Use TLS on links between hosts to keep the contents private. Check service health with `docker compose ps`.

## Managing downloaders

Open **Administration → Downloaders**. Check existing entries first. If a service is missing, choose **Add Downloader**, enter a label, select **Downloader Type** and fill in the fields for that type. Use the internal URL above for a built-in service.

External clients are optional. For SABnzbd use its base URL and API key. For Deluge use the Web UI URL and password. Use URLs that the API and worker can reach. A container's `localhost` points to that container. Make the finished files readable by the worker.

## Monitoring the download queue

When someone presses **Play** for a missing title, the built-in downloader gives that request priority. It can promote a queued or running job in place. Background transfers on that downloader yield at the next checkpoint and resume automatically once playback downloads finish. Explicit pauses and speed limits stay in effect. Browsing a library or checking availability leaves priorities unchanged.

If a Usenet provider temporarily stops responding, the downloader keeps the same jobs and their saved progress. It retries when the provider is available again. Check the provider settings if the queue stays idle.

**Dashboard → Active Downloads** shows transfers in progress. **Administration → Downloads** shows the queue and refreshes it regularly. Check the title, progress, speed and error before retrying.

- **Pause all** and **Resume all** affect the configured queue across clients.
- **Limit (KB/s)** sets a rate limit on clients that support it. Use `0` to remove the cap.
- For a single job, use the available actions on its row. Check what will happen to the files before removing a transfer.

## Recovering an interrupted import

Update the API, worker and both built-in downloaders together. Each built-in download keeps its job ID across retries. If a third-party client loses the reply to a submission, check its queue before retrying manually. Streamarr leaves an uncertain submission pending to avoid fetching the same release twice.

After a transfer finishes, Streamarr saves the import path and file list. If the library mount is temporarily unavailable, restore the mount and let the worker retry. A missing mount does not blacklist the release. The worker stops after seven deliveries. Check storage and worker logs before reimporting.

## A completed download still will not play

1. Check that the selected [indexer categories](indexers.md) match the release and its protocol has a configured client.
2. For Usenet, check provider access, verification and extraction. A transfer can reach 100% before processing is complete.
3. Check the worker can read the finished file through its container path. Review webhook errors and [Tasks and Logs](monitoring.md).
4. Confirm the import matched the intended movie, episode, album or book. Review [import mode and recovery](acquisition.md#inspect-and-recover-files) before deleting the download copy.
