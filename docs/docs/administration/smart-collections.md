---
description: Build automatic Streamarr collections using library rules and external lists from Trakt, IMDb or Letterboxd.
---

# Smart Collections & Overlays

Use **Smart Collections** to populate lists, **Poster Overlays** to add badges to artwork and **Mass Operations** to edit matching metadata. These actions have different scopes. Start with a narrow filter and review a preview or dry run when available.

## Smart Collections

Choose **Administration → Smart Collections → Add rule**. A rule reads a source, matches titles to your catalog and updates a list. Anyone with access can add the list to [their Home or library page](../user-guide/dashboard.md#customise-a-page).

### A list of local movies from the 1990s

1. Name the rule, set **Media type** to `MOVIE` and choose `library_filter` as the **Builder**. This source reads your own catalog and needs no external API key.
2. Expand **Builder config (JSON)**. Set **Decade** to `1990` and **Sort** to `release_date`. This includes 1990 through 1999. A decade overrides separate year limits.
3. In **Filters (JSON)** enable **Require files**. Leave **Automatically import and monitor missing movies** off.
4. Choose `SYNC`, set a schedule and save. Use **Run now** to queue the first run. Open **History** to check the result, then look for your list under **Administration → Lists**.

### Rule anatomy

| Field | What it controls |
|-------|------------------|
| **Media type** | Match only movies (`MOVIE`) or only shows (`SHOW`). |
| **Builder** | Select an external source or the local library. |
| **Builder config (JSON)** | Choose what to fetch. The form changes with the builder. |
| **Filters (JSON)** | Narrow the matches by rating, release year, age, availability, original language, genres or files. Some sources omit ratings or language. |
| **Sync mode** | `SYNC` removes titles that leave the results. `APPEND` keeps old entries and adds new matches. |
| **Max items** | Limit the number of candidates before filtering. The form starts at 80 and accepts 1 through 2000. An appended list can grow across runs. |
| **Cron** | Specify a schedule in UTC. The form starts with `0 */6 * * *` for every six hours. The scheduler checks for due rules once a minute. |

### Builders

| Builder | Pulls from | API key |
|---------|-----------|---------|
| `tmdb` | TMDB charts (popular, trending, top rated, now playing, upcoming) and full `discover` queries | Required |
| `trakt` | Trakt charts (trending, popular, watched, anticipated) | Required (client ID) |
| `mdblist` | MDBList lists | Required |
| `imdb` | IMDb charts (Top 250, MovieMeter, …) and public lists by list ID | None |
| `letterboxd` | Letterboxd user lists, a user's watched films, popular this week | None |
| `mal` / `anilist` | MyAnimeList / AniList anime charts, seasonal and genre listings | None |
| `library_filter` | Your own catalogue (year/decade ranges, genre, sorting) — no external calls | None |

The builder picker indicates when a key is required. The worker reads `smart_collections.api_keys` by builder name, such as `tmdb`, `trakt` or `mdblist`. There is no dedicated form for those keys. If your server has no key for a source, start with `library_filter`.

### When a title is missing

Streamarr matches by media type and external ID. If a source provides a title and year, a unique match can also resolve it. **History** shows how many titles were added, removed or left unresolved, along with any errors.

For custom movie rules, **Automatically import and monitor missing movies** can import up to 25 unresolved TMDB movies per run when the Movies library exists. This happens before the final filters. The worker checks the matches again, leaves unresolved titles out of the list and enables monitoring for matching movies that have no monitoring source. Adding a catalog entry does not guarantee a playable file. Check [acquisition rules](acquisition.md) for what happens next.

### Built-in rules

Check the existing rules before creating a new one. Some streaming-service rules use `watch_region: US`. Check the source region and create a custom rule when the built-in settings do not fit your catalog. System rules restrict editing and deletion. Check the last run and history before enabling a schedule.

## Poster Overlays

Open **Administration → Libraries**, select a library and open **Cards & overlays**. Choose **Poster** or **Continue**. The two tabs have independent switches for the badges below. Switch a badge on or off to see the effect on the example cover. Each switch saves immediately. The example uses sample data. On real posters a badge appears only when Streamarr has the information and the viewer can access it.

| Library | Available badges |
| --- | --- |
| Movies and shows | Availability, resolution, HDR, age rating and progress |
| Music | Availability, file format, age rating and progress |
| Games | Availability, age rating, active play time and parking countdown |
| Books and audiobooks | Availability, file format, age rating and progress, configured separately |

The **Continue** tab also controls the release year. Availability is off by default on Continue cards. The progress bar follows the current episode or track. For games, active play time and the parking countdown have separate switches. They start enabled on Continue cards and disabled on posters. Built-in badges respect the viewer’s permissions, playback rules and progress. They leave the source artwork unchanged.

### Live previews

In **Cards & overlays → Live preview**, choose the behavior of **Continue** and **Detail page backdrop** independently. Choose **Cover only** to avoid requesting preview images. Use **Still image** for a single frame. Restrictions under **Over Streamarr Link** can reduce or disable previews when away from home.

- **Games** can show silent live images, including while a game is parked. Small cards use up to 6 JPEG frames per second. Detail pages support up to 30 FPS and a maximum width of 2,560 pixels. The lowest applicable server, network and device limit wins. Watching a preview never takes a controller or extends a session. Set the [encoder limit](game-streaming.md#preview-capacity) on each Coordinator.
- **Movies and shows** can follow the active scene using existing seek thumbnails. Choose an interval from 10 to 60 seconds. This reads playback position without starting another player or changing progress. If a preview is unavailable, the artwork stays visible.

### Custom artwork

Choose **Add template** on the **Poster** tab to place images or text on posters or backdrops. Use the stacking order to position one template over another. Templates shared between movies and shows are visible in both libraries.

Group conditions with *all* or *any*. For example, check `resolution.height` or `codecs.video`. You can also filter by title, media type, year, availability, minimum age, genre and audio codec. Without a condition, the template applies to every item in scope.

Paste a media item GUID into the preview before saving. To update existing artwork, choose **Render images again** from the template menu. The worker renders artwork after imports and file probes, on request and during scheduled checks. Streamarr can show the original image until the render is ready.

### Artwork and metadata caching

With `STREAMARR_ARTWORK_CACHE_ENABLED=true` (the Compose default), the server shares provider images between preloading, overlay rendering and client requests. The source URL and transform options identify a variant. A poster and a backdrop can therefore have separate cache entries even for the same title.

Android and browsers reuse images through their HTTP cache. Authenticated overlay responses are private and vary by authorization. A queued overlay can replace the fallback after 15 seconds. Other overlay responses may be reused for ten minutes.

The local metadata cache uses IndexedDB and separates servers, accounts and interface languages. While signed in, the client syncs metadata for every accessible server file and its parent titles, subject to available device storage. It checks 16 version hashes on startup, reconnection, foregrounding and every 15 minutes while visible. Only changed ranges are fetched. A separate 32 MiB budget applies to transient API responses, with a 2 MiB limit per response. Series hierarchies, album tracks and person credits are fresh for five minutes and can be displayed during a background refresh for up to 24 hours. Details can show a cached preview while the app checks current files, releases and availability. Signing out clears cached metadata. Android uses the catalogue for descriptions and episode labels and saves small covers for downloads. Only permitted, unexpired files downloaded to that device can play offline. The catalogue itself grants no playback rights.

## Mass Operations

Open **Administration → Mass Operations → Add rule**. Select a narrow set of items by type, year, age, availability, genre or file presence. Each rule applies one change.

| Action | Effect |
|--------|--------|
| Set genres | Add to or replace an item's genres |
| Set parental rating | Override `min_age` |
| Set availability | Override availability status |
| Set description / poster URL | Override the field |
| Clear a field | Blank description, tagline, artwork paths, content rating, or `min_age` |

Leave the schedule empty for manual runs or enter a cron schedule. Use **Dry run** first. Review the counts and sample item GUIDs, then apply from the result or choose **Run now** when ready.

## All Lists

Open **Administration → Lists** to see **All Lists**, including system lists and lists owned by users. Filter by type or visibility. Check the owner and counts before deleting a list. If a smart collection manages a list, review its rule first.
