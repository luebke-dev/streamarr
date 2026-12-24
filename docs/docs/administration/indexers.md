---
description: Connect Newznab and Torznab indexers to Streamarr for automated release searches and downloads.
---

# Indexers

Indexers are the search services Streamarr queries to find **releases** — downloadable copies of movies, episodes, music, games, and books. Every automation feature that acquires media (Smart Play, [favorites](../user-guide/favorites.md) auto-download, quality upgrades, RSS sync) searches through the indexers configured here. The releases they return are downloaded by a [download client](downloaders.md).

## Supported types

| Type | Protocol | Typical use |
|------|----------|-------------|
| **Newznab** | Usenet indexer API | NZB indexers |
| **Torznab** | Newznab-compatible API for torrents | Jackett, Prowlarr, native Torznab trackers |

## Reading the overview

Open **Administration → Indexers**. Each card shows the protocol, host, priority, number of selected categories, media types and RSS setting. A green check means the indexer is enabled. Use **Test Connection** in the editor to check reachability.

The cards appear in priority order, lowest number first. With four or more indexers, you can sort the list or search by name, protocol, host, media type or category.

While the page is visible, it reads the current configuration from Streamarr every 30 seconds. Refreshing the list does not contact the providers. **Last RSS poll** shows when Streamarr last attempted a poll. A dash in the RSS field means the indexer has no RSS support.

## Adding an indexer

Choose **+** at the bottom right. During initial setup, use **+** next to **Indexers** to open the same two steps without leaving setup.

### Step 1: Connection

| Field | Description |
|-------|-------------|
| **Name** | A descriptive label |
| **Type** | Newznab (Usenet) or Torznab (Torrent) |
| **Host / URL** | e.g. `https://indexer.example.com` |
| **API Key** | Your personal API key from the indexer |
| **Use SSL** / **Verify SSL certificate** | Connection security options |
| **Enabled** | Whether the indexer participates in searches |
| **RSS sync** | Periodically check the indexer for new releases |
| **Priority** | Lower numbers are queried first (default `25`) |

Choose **Test Connection** to request the category list from the provider. The wizard advances when the provider responds successfully. Some providers publish this list without checking the API key, so a successful test alone does not guarantee access to searches or downloads.

### Step 2: Categories

Select the categories you want to search. Each selected category has the following settings.

- **Media Type** — Movies, Series, Music, Games, Books, Audiobooks, or Other. Pre-filled from the standard Newznab ID ranges (2000s → Movies, 3000s → Music, 5000s → Series, 6000s → Games, 7000s → Books).
- **Languages** and **Resolutions** (optional) — hints describing what this category contains.

!!! tip "Category hints improve scoring"
    Language and resolution hints are used as fallbacks: when a release title itself doesn't reveal its language or resolution, the category's hints are applied before scoring. This helps a lot with single-language indexer categories (e.g. a "Movies/German" category).

## Editing an indexer

Open the **⋮** menu on the card and choose **Edit**. During initial setup, use the pencil button.

- Leave **API Key** empty to keep the saved key. Streamarr never sends that key back to the browser.
- Choose **Continue without test** to edit the saved mappings without contacting the provider. For a fresh category list, choose **Test Connection**. If the provider requires authentication for this request, enter the key again.
- **Saved categories** includes mappings the provider no longer lists. You can uncheck a category and select it again before saving to restore its settings.

To remove an indexer, choose **⋮ → Delete** on its card and confirm the name in the dialog.

## How a search works

Streamarr chooses enabled indexers with categories matching the library. It can search movies and episodes by external ID, fall back to text and combine results across sources. Search behavior depends on the indexer’s advertised capabilities. Episode searches can include season packs.

If a search is empty, check the selected categories, the protocol, indexer errors and [System health](monitoring.md). Try a title whose metadata and identifiers you can verify.

### Music searches

Enable the music categories your indexer supports and configure a matching [download client](downloaders.md). A catalog provider supplies names and tracklists. The indexer finds files.

For a song, Streamarr looks for the artist and album as well as a matching track. Each Newznab or Torznab indexer gets its own search. If structured music search is unsupported or yields no suitable result, Streamarr tries a text query in the same categories. It rejects artist-only matches. An authentication or rate-limit error stops requests to that indexer for the search.

If two networks offer the same release, Streamarr keeps both download options and checks which clients you configured before automatic selection. When a release contains an album, Streamarr matches files by tags, disc, track number and title. Only use sources you have permission to access.

## Release matching and scoring

The server checks whether a result matches the title, media type, season or episode and release policy. It filters unsuitable results, then ranks candidates by the [library profile and scoring rules](libraries.md). A matching release still needs a compatible [downloader](downloaders.md). Open **Acquisition** on a supported detail page to inspect the decision.

## RSS sync

Enable **RSS sync** on each indexer you want to poll. Under **Administration → Settings → Automation**, enable **Check indexers for new releases via RSS** and set the interval in minutes. This is separate from searching for a specific title.

For monitored favorites, check the server and account permissions and the [favorites automation switches](system-configuration.md#automation). A successful RSS poll alone does not guarantee a download.
