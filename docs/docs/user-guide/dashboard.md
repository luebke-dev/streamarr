---
description: Find your next episode, continue an album or rejoin a game from Home. Choose which rows appear and in what order.
---

# Home and libraries

**Home** brings the libraries you can access together. Open a library to focus on one kind of media. For example, the recommendations in **Music** stay within music.

[![Home with a featured show and a Continue row for a game and an episode](../assets/screenshots/previews/home-800.webp)](../assets/screenshots/home.jpg)

## Which titles appear here?

Home and library rows show titles you can access with a file in the library, a configured game launch or a matching release your server can download. A show, artist or album can appear when just one episode or track qualifies. More titles may appear in [Search](search.md), in your full lists and in your history.

Browsing uses the latest library scan and known releases. It neither contacts each indexer nor starts any downloads. If a storage device goes offline or a release disappears, playback can still fail.

### Reading poster badges

Each poster shows one availability icon. On Android and desktop, a **down arrow in a filled turquoise circle** means the title is saved on this device. An **outlined circle** means only part of a series or album is saved. The icon reflects the files available to the current account on that device.

A **green check** means the title is on the server. A **blue cloud** marks a release available on demand. The video badges use the server file when available. Otherwise, Streamarr shows the resolution and HDR status of the release it would choose under your language and quality rules, when known.

A series shows the most common resolution among the episodes you can access. Each episode with a known resolution counts once. If two resolutions are equally common, the lower one wins. Hover over the badge to see the episode counts. Administrators can [choose the badges for each library](../administration/smart-collections.md#poster-overlays).

## Continue

The row changes as you watch, listen, read or play. Its name can change in a single library, for example to **Continue Listening**.

| Card | Where it takes you |
| --- | --- |
| Movie or episode | Resume at the saved position. After a completed episode, the next available episode can take its place. |
| Music | In the current app, select the cover to open the album, or the artist if the song has no album. Press play to resume the last track in that group. |
| Book or audiobook | Return to your saved reading or listening position. |
| Game | Rejoin a running session. The border pulses while the game runs on the server. **Parked** means no display is connected. |

When you play a game and watch a video alongside it, Streamarr can show the two cards together. You can still open each one separately.

[![A connected game and video session on Home](../assets/screenshots/previews/paired-session-800.webp)](../assets/screenshots/paired-session.jpg)

For older items, open [Viewing History](history.md).

## See all titles in a row

Scroll to the last card in a genre, list, **For You**, **Favorites**, **Recently Added** or **Trailers** row and select **See All**. [Search](search.md) opens with the row’s filters. For example, **For You** in Movies only shows movie recommendations. On Home it combines recommendations across your libraries.

Each title appears once per page. **Continue** has first choice, followed by the other rows in the order you see them. Hidden rows reserve no titles. If a movie belongs to two genres, the first row gets it and the second can show another movie. **See All** still includes every matching title.

Automatic genre rows on Home normally need at least five matching titles. You can still find smaller genres in Search and on individual library pages.

## Change your Home rows

1. Open **Settings → Home**.
2. Choose the rows to show and use the arrows to move them up or down.
3. Select **Save**. To return to the server's layout, select **Reset** and then **Save**.

These preferences apply to your account. Administrators can [edit the shared layout](../administration/page-layouts.md) on Home and library pages, including featured titles, collections and genre rows.

## Find your way around

- On a phone, use **Home**, **Search** and **Library** in the bottom bar. Open **Library** to find your libraries and lists.
- On a larger screen, the toolbar includes your libraries and [My Lists](lists.md). Select the magnifying glass or press `/` to [search](search.md).
- Select your initials or profile picture to open [Settings](settings.md) and [Viewing History](history.md). The [audio player](music.md#the-audio-player) stays available while you browse.
