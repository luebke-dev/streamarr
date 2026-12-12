---
description: Create your first Streamarr administrator, connect a media folder, scan local files and open your first title. Add metadata and automation when ready.
---

# Quick Start

## 1. Run the setup wizard

After [installation](installation.md), open [the setup wizard](http://localhost:3000/install) on the server or through your SSH tunnel.

1. Choose a server name and language.
2. Check storage and permissions. You can repeat the checks. A GPU is optional for direct playback.
3. Enter the first administrator’s name, email and password. Review the details and complete setup.
4. Streamarr signs you in and opens **Administration → Setup**. If prompted, sign in with the account you just created.

### Play your first file

1. With the default Compose layout, put a browser-compatible movie in `data/library/movies` beside `compose.yaml`. For a custom data directory, use its `library/movies` folder. Give UID 1001 read access.
2. Select **Movies** under **Libraries**. Check the suggested name, plugin and container path (`/library/movies`), then select **Create**.
3. Select **Skip optional steps and review**. Leave the scan enabled and select **Finish and start scan**.
4. Open a local title from the scan results and press **Watch**. If the results are empty, check the mount and permissions, then rerun the scan under **Administration → Tasks**.

The scan continues in the background. You can reload the progress page or return to `/admin/setup` to configure additional libraries, playback, providers and the public address later.

## 2. Configure metadata providers

Go to **Administration → Metadata**. Each provider shows whether it is **Configured**, **Not Configured**, or needs no configuration at all. Expand a provider, enter its credentials, use **Test Connection**, and save.

| Provider | Used for | Credentials |
|----------|----------|-------------|
| TMDB | Movies & shows | API key (Bearer token) |
| TVDB | TV shows | API key, optional subscriber PIN |
| IGDB | Games | Twitch Client ID + Client Secret |
| Spotify | Music | Client ID + Client Secret |
| MusicBrainz | Music | none required |
| OpenLibrary | Books | none required |

!!! tip "Optional metadata"
    If you configure a compatible provider before creating the library, Streamarr can select it automatically. You can also add artwork and descriptions after the first scan.

See [Metadata Providers](../administration/plugins.md) for details.

## 3. Create your libraries

Go to **Administration → Libraries → Create Library** and create one library per media type you want to serve: **Movies**, **Shows**, **Music**, **Games**, **Books**, or **Photos**.

- **Library Type** — the media type; the matching library plugin and metadata provider are selected automatically.
- **Library Name** — a unique name.
- **Library Path** — where files are stored. The path must be an **existing directory** visible to the backend, e.g. `/library/movies`.

!!! warning "One library per type"
    Only one library of each type can be created.

Per-library settings — file naming templates, download rules, and quality/release scoring — are covered in [Libraries](../administration/libraries.md).

## 4. Wire up download automation (optional)

Skip this section if you only stream existing files. With at least one indexer and one download client configured, **Smart Play** works: pressing play on an item you don't have yet searches your indexers, downloads the best-scored release, and starts streaming.

=== "Indexers"

    **Administration → Indexers → Add Indexer.** Choose **Newznab** (Usenet) or **Torznab** (torrents), then enter a name, the host/URL, and your API key. The form tests the connection before saving (you can also continue without a test). Options include RSS sync and per-indexer priority. See [Indexers](../administration/indexers.md).

=== "Download clients"

    Under **Administration → Downloaders**, configure a built-in Usenet, BitTorrent or Spotify service or connect an external client. See [Download Clients](../administration/downloaders.md) for the corresponding Compose profiles and credentials.

## 5. Import trending content (optional)

To fill empty libraries and the home page with popular titles, go to **Administration → Tasks** and run the trending refresh tasks in the **Metadata** category:

- **Trending Movies Refresh** and **Trending Shows Refresh** (from TMDB)
- **Trending Games Refresh** (from IGDB)
- **Trending Music Refresh** (from Spotify Charts)

Each task imports the current trending items into the matching library and keeps a trending list up to date. These tasks also run automatically on a schedule.

## 6. Invite your users

Registration requires an invite by default. Go to **Administration → Invites → Create Invite**, optionally set a description, expiry date, and maximum number of uses, then copy the invite link and share it. The link opens the registration page with the invite applied.

Alternatively, create accounts directly under **Administration → Users → Add User**. Organize users into groups with library access, streaming limits, and parental controls — see [Users & Groups](../administration/user-management.md).

## Next steps

- [Dashboard & Home](../user-guide/dashboard.md) — the home page and its configurable sections
- [Streaming & Playback](../user-guide/streaming.md) — direct play, transcoding, and the player
- [Administration Overview](../administration/overview.md) — everything else in the admin area
