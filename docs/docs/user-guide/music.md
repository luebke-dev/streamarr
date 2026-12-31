---
description: Find local music by artist, album or song, play an album in disc order and continue listening on a second device.
---

# Music

Open **Music** to browse the albums on your server. Tap a cover to see the tracks or use the play button on the featured album. You can keep listening while you browse.

[![Music library with Wu-Tang Clan albums, a singles collection and the mini player](../assets/screenshots/previews/music-800.webp)](../assets/screenshots/music.jpg)

## Find music

**Albums**, **Artists** and **Songs** narrow the results. Try an artist and a title together, in either order. For example, `Morning Choir Open Window` and `Open Window - Morning Choir` both find the same local track. **Favorites** shows your saved music. You can save a song, its album and the artist separately.

- Local search works without a streaming account. Streamarr reads audio tags and uses folder and file names when tags are missing.
- MusicBrainz supplies artists, releases and tracklists. When a lookup takes longer, the Music search shows playable local results first. If part of the catalog is unavailable, Streamarr tries the missing sections again. You can also select **Search again**.
- An administrator can import a selected result. Opening an artist saves their profile. Large discographies load in the background. Select a release to import its tracklist.

## Mixes and artist radio

Open a mix below the featured album. Start with any song or add individual tracks to your current queue. Each mix contains up to 30 available songs. The selection updates when you open it.

| Mix | How Streamarr selects songs |
| --- | --- |
| **Daily mix** | Rotates picks each day, alternating artists and favoring ones you listen to often. |
| **On repeat** | Ranks songs by the number of times you finished them. |
| **Rediscover** | Starts with songs you last finished at least two weeks ago. |
| **Explore** | Picks songs you have never played to the end. |

Select **Artist radio** on an artist or song page. Streamarr looks for matching artists and genres in your library. If your administrator has enabled [ListenBrainz](../administration/plugins.md#music), similar artists can join the selection. Radio, mixes and preloading use files already on the server. They never start a download from an indexer.

## Release Radar

Open **Music → Release Radar** to see a private playlist that updates in place every Friday. You can bookmark it. To include an artist you have just discovered, mark the **artist** as a favorite. The next update includes them even if you have never played their music.

Streamarr also checks artists with at least three completed plays in your last 90 days. Repeat plays count. For each play, the artist must have the first credit on the song. Each artist needs a MusicBrainz match.

**Not interested** takes precedence over favorites and listening history. Hiding an artist also removes their songs from your current Release Radar. You can hide an album or a single song instead. This leaves your favorites, other playlists and listening history intact. Undoing the exclusion makes the music eligible again at the next refresh.

The playlist includes up to 30 songs, with at most three per artist. It uses the [first release date of the recording](https://musicbrainz.org/doc/MusicBrainz_API/Search#Recording) from Saturday through Friday. Reissuing an older recording does not make it new. A week without qualifying releases can leave the playlist empty.

The weekly check imports metadata only. Selecting a song uses the usual playback and availability checks. If MusicBrainz cannot answer, Streamarr keeps your previous playlist and retries later.

## Artist pages

Browse albums, EPs, singles and other releases by type. An administrator can select **Refresh Metadata** to update the discography. If the lookup fails, the previous list stays available. [Metadata settings](../administration/plugins.md#music) also let an administrator enable biographies from linked Wikipedia articles.

**Popular tracks** shows songs from your server ranked by ListenBrainz. The list includes tracks where the artist has the first credit. Select **Show all** to expand the first five results to as many as 19. If ListenBrainz is unavailable or has no matching tracks, **Your most played** uses completed plays in your own [viewing history](history.md). The section stays hidden until there are results.

If an album is split across several entries, ask the server administrator to [check its artist and disc tags](../administration/libraries.md#music){ #organize-files }.

[![Enter the Wu-Tang (36 Chambers) with C.R.E.A.M. playing from the track list](../assets/screenshots/previews/audio-800.webp)](../assets/screenshots/audio.jpg)

## The audio player

Select **Listen** to play an album or choose a song to start there. When only part of an album is on the server, the queue favors available tracks. Choose a missing song explicitly to request it.

You can mix songs, albums and artists in a music playlist. When you press **Play**, Streamarr expands each album or artist into the tracks you can already play, in disc and track order. If you send a long queue to another device, the receiving player gets up to 500 tracks, including the one you selected.

[![C.R.E.A.M. in the expanded player with album artwork, a seek bar and playback controls](../assets/screenshots/previews/music-player-800.webp)](../assets/screenshots/music-player.jpg)

| Action | How it works |
| --- | --- |
| Expand or collapse | Select the cover in the mini player. Use the down arrow to return to browsing. |
| Browse | Select the song title, artist or album in either player to open its details. Links appear when the catalog has a matching entry. |
| Swipe | Swipe left on the mini player or the large cover for the next song. Swipe right for the previous song, even after three seconds. |
| Play next | While music is playing, use the queue action beside a song or album to play it next or append it. |
| Queue | Select another entry to jump there, or remove a track. The queue follows shuffle order. |
| Previous | Restarts the current song after three seconds. Press again to go back. |
| Shuffle and repeat | Shuffle upcoming songs or repeat one track or the full queue. The player remembers these settings. |
| Save | Select the heart in the player to save just the current song to Favorites. Use the list button to add it to a playlist. |
| Lyrics | Open the microphone icon to show available lyrics. Select a line in synchronized lyrics to seek to it. |
| Change device | Open the [device selector](devices.md) to choose a playback target. Supported Streamarr clients can receive a queue. |

To move a playing song, open the player’s device menu and choose another connected Streamarr client signed in to your account. The sending player pauses once the other device confirms playback of the same song at the expected position.

**Continue Listening** groups tracks by album. A track without an album is grouped under its artist. Select the cover to open the album or artist. Use the play button to continue the most recent track at its saved position. Streamarr restores the last queue reported for that song on your signed-in devices, including shuffle order, repeat and intentional duplicates. Your current permissions and file availability apply. Without a saved queue, the player falls back to the available album tracks.

To keep your current queue as you switch devices, use [remote control](devices.md#remote-control). On [Android](android.md), check the system media controls for play, pause and track changes.

If your connection drops during a song, the player tries to reconnect at the last playback position. Pausing, closing the player or starting another track cancels the retries.

### Music playback settings

Open **Settings → Playback → Music playback**. These options belong to your account.

- **Preload the next track** prepares one song near the end of the current one. It is on by default. The precise timing depends on the device and audio format.
- **Crossfade** overlaps the end of one song with the start of the next. Choose up to 12 seconds or leave it off. Short tracks use a shorter overlap. Turn on preloading to use this option.
- **Volume normalization (ReplayGain)** uses tags already in your files. Match individual songs or preserve differences between songs on an album. Album mode falls back to track gain. Files without suitable tags keep their original level.
- **Play similar music** continues a finished queue with tracks from your library. It is off by default. Select **Artist radio** to start a station explicitly.

These settings leave audiobook speed and chapter playback unchanged.

### Save an album or playlist

In the Android or desktop app, open an album or music playlist and select the download icon. Your account needs offline access. Streamarr saves available songs once per device and preserves the order of the list, even if a song appears more than once. Open your saved music on that device to listen offline. Desktop offline playback supports files up to 192 MiB per song.

Select the stop button to finish the current file and pause the batch. Select download again to save any missing songs. Changes to the server playlist take effect the next time you save it. A song can become unavailable if your offline access expires or the server revokes it.

### On a phone

The mini player stays above the navigation bar. Tap the cover to expand it. Open **Queue** to pick a different song or remove a track. The device icon sends your queue to another signed-in device.

<div class="phone-shots" markdown="1">

[![Music library with the mini player above the navigation bar](../assets/screenshots/previews/music-mobile-320.webp){ loading=lazy }](../assets/screenshots/music-mobile.jpg)
[![Full-size cover and playback controls on a phone](../assets/screenshots/previews/music-player-mobile-320.webp){ loading=lazy }](../assets/screenshots/music-player-mobile.jpg)
[![Album queue with C.R.E.A.M. highlighted and a remove button for each song](../assets/screenshots/previews/music-queue-mobile-320.webp){ loading=lazy }](../assets/screenshots/music-queue-mobile.jpg)

</div>

[Music screenshot credits](../assets/screenshots/credits.md#music)

## Local lyrics

Open **Lyrics** to follow a song. With timed lyrics, select a line to jump to that part of the track. If the panel is empty, the server administrator can [add lyrics alongside the music](../administration/libraries.md#lyrics).

## Playing missing songs

If a selected Streamarr device already has a video open, choose **On this device** to leave that video alone. Choose the remote device to stop that specific video and play music there. You can also cancel without changing playback.

On an album without local files, **Listen** requests one song. When the server imports a full album for that request, the player adds the available tracks in disc order if you have left the queue unchanged.

With on-demand access enabled, Streamarr can search your [music indexers](../administration/indexers.md#music-searches) for the song or its album. It chooses a release compatible with a configured [download client](../administration/downloaders.md). Playback can begin when the selected track has been imported. A matching catalog entry alone does not guarantee a playable file.

If the title stays unavailable, check your permissions, the music categories on each indexer and the download client's access to the library directory.

## What's That Song?

While watching a movie or episode, select the waveform beside the heart in the [video player](streaming.md#player-controls). **Identify Song** works in the browser, on desktop and on Android while connected to your server. Streamarr uses the audio in the server file at your playback position. It does not use your microphone.

The server extracts a short sample with FFmpeg and uses Shazam for recognition. A match can include the title, artist and album. If no match appears, try a section with less dialogue. If extraction fails, ask your administrator to check the [compute configuration](../administration/transcoding.md).

## Next Steps

- [Search](search.md) — find and import new music
- [Streaming & Playback](streaming.md) — the video player and Smart Play in detail
- [Favorites](favorites.md) — heart what you love
- [Lists & Collections](lists.md) — build your own playlists
