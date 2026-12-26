---
description: Find previous movies, episodes, games, music and books, see how long a game ran and remove individual history entries.
---

# Viewing History

Select your initials or profile picture in the toolbar. Under **My account**, choose **Viewing History**. You can also open `/history`.

## Find an older entry

Streamarr groups your activity by day. Scroll down to load earlier days automatically.

- Use **All media** to choose Movies, Shows, Games, Music or Books.
- Switch between **All**, **In Progress** and **Completed** to narrow the results.
- Look for the show name and episode number to find a particular episode. Game entries show the session duration when Streamarr has recorded one.

Playing a song again or restarting a movie or episode can create another entry. The counter shows which play you are looking at. Pausing, seeking and resuming the same playback update the existing entry. Earlier versions kept only the latest progress for each title, so counts include only the records available on your server.

For the next episode or an active session, use [Continue on Home](dashboard.md#continue). An entry in history can remain after a game has ended.

## Statistics

Open **My account → Statistics**. Choose a period and select a library in the color legend to filter the report. Choose **All libraries** to compare them side by side. You can [change library colors](settings.md#appearance) for your account.

The two buttons at the top show **Active time** and **Plays**. The report opens on active time when measurements are available. Choose **Plays** to count starts instead. Tap a bar to see each library’s share for that date range. The title ranking also follows your selection.

In the day and hour chart, tap a square to see time spent in each library or how many plays began that hour. A session from 20:45 to 21:15 contributes 15 minutes to each hour and one start at 20:45. Dates and hours use the time zone of the device viewing the report.

**Active time** uses the intervals between playback updates. Pauses, parked games, large gaps and jumps in playback position do not add time. Two simultaneous streams each contribute their own time. The report shows how many plays have measurements. A dash means no time was measured. Earlier entries still count as plays. A saved game session length or an offline playback position cannot establish active time.

Under **Playback technology**, select a connection to see client types, screen and stream resolutions, codecs and network types when available. Administrators can see [the reports for individual users and the whole server](../administration/dashboard.md#playback-statistics).

## Remove an entry

Use the remove action on the entry and confirm. This removes that history record and its measurements for your account. The library file stays on the server. If you played the same title before, an earlier record can still appear.

To change whether a movie or episode counts as watched, use the watched control on its detail page.
