---
description: Find movies in Streamarr, select a release and use Smart Play to download and watch titles missing from your server.
---

# Movies

Open **Movies** or [search](search.md) for a title. Select a poster for the synopsis, artwork and actions. The rows on the Movies page depend on your server’s [layout](../administration/page-layouts.md).

## The media detail page

[![Interstellar with the Watch button, movie actions and cast beside the synopsis](../assets/screenshots/previews/movie-800.webp)](../assets/screenshots/movie.jpg)

### Actions

| Button | What it does |
|--------|--------------|
| **Watch** | Starts Smart Play (see below) |
| **Notify when available** | Shown instead of *Watch* when the title has no playable source yet — marks the title as *Watching* so it is tracked for you |
| **Add to List** | Opens a dialog to pick one of your [lists](lists.md) |
| **Favorite** | Heart icon — adds the title to your [favorites](favorites.md) |
| **Like** / **Not interested** | [Rate this movie](favorites.md#adjusting-personal-recommendations) or select the same thumb again to clear your vote |
| **Mark as played** / **Mark as unplayed** | Change the movie’s watched status |
| **Report Problem** | Select the flag to report an issue with the movie. |
| **Acquisition** | Admins can select the sliders to review release decisions for this movie. |
| **Instant Mix** | Starts playback of a mix of similar items |
| **Refresh Metadata** | Admin only — fetches fresh metadata from the providers |

!!! tip "Monitored favorites"
    A favorite can be **monitored** (shown by a badge on the heart button: "Monitored — auto-downloading & upgrading"). Monitored titles are downloaded automatically when releases appear and upgraded when better-quality releases show up.

### Below the hero

- **Overview** — the plot summary
- **External Links** — buttons that open the title on external sites in a new tab
- **Cast** lists names and roles beside the synopsis on wide screens. On smaller screens, swipe through the portraits to see the names and roles below them. Select a person to browse their movies and shows. The **Info** tab contains their biography and external links when available.
- **Similar to …** — a row of related movies and shows

Shows add a season/episode browser on top of this — see [Shows in Detail](shows.md).

!!! note
    Admins additionally see a management panel with the media files (codec info, probing), scored releases, active downloads, and repair tools for subtitles and artwork. Regular users don't see this section.

## Get a missing movie

Use **Watch** when it is available. If the file needs to be acquired, [Smart Play](streaming.md#smart-play) checks your access and the server's download options. Depending on the server, you may be able to request the movie or follow it with **Notify when available**.

A server download adds a movie to the shared library. To keep a copy on your phone or desktop, use the [device download](devices.md#offline-downloads) action once the movie is available.
