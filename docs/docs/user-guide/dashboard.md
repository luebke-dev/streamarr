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

Select the **image** to continue. Select the **title** underneath to open details, even while a game is running. Press and hold the card, right-click it or use **Shift+F10** for details, favorites and recommendation controls.

| Card | What happens when you select the image |
| --- | --- |
| Movie or episode | Resume at the saved position. After a completed episode, the next available episode can take its place. |
| Music | Resume the last track in the album at its saved position. The title opens the album, or the artist if the song has no album. |
| Book or audiobook | Return to your saved reading or listening position. |
| Game | Start the game or reconnect to a **Parked** session. The border keeps pulsing while the game runs on the server. |

When another device is playing a title, select the image to **Take over** or **End stream**. If several devices are playing that title, choose the device first. Taking over a movie, episode or song pauses the original player once this device starts playing. Only games offer [**Join**](games.md#switch-devices-during-a-game), which keeps the other device connected.

A game and its picture-in-picture video can share a frame. Select the video image to move or end just that playback while the game keeps running. Ending the game requires confirmation and affects everyone connected to it.

[![A connected game and video session on Home](../assets/screenshots/previews/paired-session-800.webp)](../assets/screenshots/paired-session.jpg)

For older items, open [Viewing History](history.md).

## See all titles in a row

Scroll to the last card in a genre, list, **For You**, **Favorites**, **Recently Added** or **Trailers** row and select **See All**. [Search](search.md) opens with the row’s filters. For example, **For You** in Movies only shows movie recommendations. On Home it combines recommendations across your libraries.

Each title appears once per page. **Continue** has first choice, followed by the other rows in the order you see them. Hidden rows reserve no titles. If a movie belongs to two genres, the first row gets it and the second can show another movie. **See All** still includes every matching title.

Automatic genre rows on Home normally need at least five matching titles. You can still find smaller genres in Search and on individual library pages.

## Customise a page

1. Open **Settings → Home and libraries** and choose the page to change.
2. Use the checkboxes to hide or show sections and the arrows to reorder them. The sliders open a section’s settings. The bin removes a section from this page and leaves its media and lists intact.
3. Select **Add section** to add a list, a genre, a saved set of search filters or another row. Available choices depend on the library. For example, choose **Games** to add **Launchers**.
4. Choose **Apply** in the dialog and **Save** on the page. Save each page separately.

To restore the selected page, choose **Reset**, then **Save**. Home and each library have separate settings for your account. Other users keep their own choices.

## Find your way around

- On a phone, use **Home**, **Search** and **Library** in the bottom bar. Open **Library** to find your libraries and lists.
- On a larger screen, the toolbar includes your libraries and [My Lists](lists.md). Select the magnifying glass or press `/` to [search](search.md).
- Select your initials or profile picture to open [Settings](settings.md) and [Viewing History](history.md). The [audio player](music.md#the-audio-player) stays available while you browse.
