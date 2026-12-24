---
description: Browse seasons and episodes in Streamarr, resume a series and automatically download new episodes as they become available.
---

# Shows in Detail

Shows use the same detail page, Smart Play, and player as everything else — this page covers what is special about them: seasons and episodes, smart resume, binge playback, and how new episodes can arrive on their own. For the basics (detail page, actions, files), see [Movies & Shows](movies.md).

## Shows, seasons, and episodes

Choose a season below the show summary to see its episodes. Use the play button beside an episode to start it directly, or open the episode for more details.

[![The Last of Us with the next episode and show actions above the season tabs, episode list and cast](../assets/screenshots/previews/series-800.webp)](../assets/screenshots/series.jpg)

Select a name or portrait in the cast list to explore the person’s filmography. You can [rate the show, a season or an episode](favorites.md#adjusting-personal-recommendations) separately using the two thumbs.

| Level | What you see |
|-------|--------------|
| **Show** | Overview, cast, season tabs and the selected season’s episodes |
| **Season** | Titled "Show · Season", with an **Episodes** list: still image, episode number, title, air date, runtime, and description |
| **Episode** | Titled "Show · S1E3", with the episode overview and its own play button |

!!! note "Season 0 (Specials)"
    Bonus content and special episodes are grouped into a "Season 0". Administrators can hide specials for everyone with the **Hide Season 0 (Specials)** switch in the show library settings.

## Which episode will play?

Open the show and check the episode next to **Watch**. If you have an unfinished episode, resume it. After a completed episode, Streamarr can offer the next one in [Continue](dashboard.md#continue). To play a specific episode, open its season and select the episode directly.

## During playback

The player shows the series name, episode number and title. **Previous Episode** and **Next Episode** move within the series. A disabled button means there is no episode in that direction. At the end of an episode, the player can advance automatically.

**Skip Intro** and **Skip Credits** depend on timing markers. Credits includes the outro. Choose whether to skip automatically in [Playback settings](settings.md#playback).

## Missing episodes

- On the server, [Smart Play](streaming.md#smart-play) checks available files and the download policy. **Notify when available** follows the selected episode in **My requests**. A release for a different episode will not trigger the alert.
- Adding a show to [Favorites](favorites.md#monitored-favorites) can enable monitoring when your administrator permits it.
- On Android, you can separately [save upcoming episodes](devices.md#automatically-download-the-next-episode-on-android) to the phone while you watch over unmetered Wi-Fi.

## Metadata & external links

Show, season, and episode metadata — titles, descriptions, artwork, air dates, runtimes — comes primarily from TMDB. When a show has been matched, the **External Links** section on its detail page links to the entry on TMDB, TVDB, or IMDb.

## Next Steps

- [Streaming & Playback](streaming.md) — Smart Play and all player controls
- [Viewing History](history.md) — Continue and your watch history
- [Favorites](favorites.md) — managing favorites
- [Watch Parties](watch-parties.md) — watch episodes together
