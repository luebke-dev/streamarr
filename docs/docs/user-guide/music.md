---
description: Find local music by artist, album or song, play an album in disc order and continue listening on a second device.
---

# Music

Open **Music** to browse the albums on your server. Tap a cover to see the tracks or use the play button on the featured album. You can keep listening while you browse.

[![Music library with Wu-Tang Clan albums, a singles collection and the mini player](../assets/screenshots/previews/music-800.webp)](../assets/screenshots/music.jpg)

## Find music

**Albums**, **Artists** and **Songs** narrow the results. Try an artist and a title together, in either order. For example, `Morning Choir Open Window` and `Open Window - Morning Choir` both find the same local track. **Favorites** shows your saved music. You can save a song, its album and the artist separately.

- Local search works without a streaming account. Streamarr reads audio tags and uses folder and file names when tags are missing.
- MusicBrainz can supply artists, release groups and tracklists. An administrator can import a selected result. Opening an artist does not import their entire discography. If a provider is busy, your local results remain available. Use **Search again** to check the missing source.
- Spotify is an optional metadata source. Playback uses files on your server.

If albums are missing, an administrator can use **Refresh Metadata** on the artist page. Streamarr looks up the linked artist and updates the list of albums, EPs and singles. A failed lookup leaves the existing list intact. Select a release to import its tracklist.

## Organize files

Use one folder per artist, then one per album. For a compilation, set the same album artist on all tracks and tag each track with its own performer. Track and disc numbers keep multi-disc albums in order. Streamarr looks for folder artwork such as `cover.jpg` and can also read a cover embedded in the audio file.

```text
Music/
  Artist/
    Album/
      cover.jpg
      CD 1/
        01 - Opening.flac
      CD 2/
        01 - Finale.flac
```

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

In the current app, **Continue Listening** groups tracks by album. A track without an album is grouped under its artist. Select the cover to open the album or artist. Use the play button to continue the most recent track at its saved position. If the song belongs to an album, Streamarr rebuilds the queue from available tracks.

To keep your current queue as you switch devices, use [remote control](devices.md#remote-control). On [Android](android.md), check the system media controls for play, pause and track changes.

If your connection drops during a song, the player tries to reconnect at the last playback position. Pausing, closing the player or starting another track cancels the retries.

### On a phone

The mini player stays above the navigation bar. Tap the cover to expand it. Open **Queue** to pick a different song or remove a track. The device icon sends your queue to another signed-in device.

<div class="phone-shots" markdown="1">

[![Music library with the mini player above the navigation bar](../assets/screenshots/previews/music-mobile-320.webp){ loading=lazy }](../assets/screenshots/music-mobile.jpg)
[![Full-size cover and playback controls on a phone](../assets/screenshots/previews/music-player-mobile-320.webp){ loading=lazy }](../assets/screenshots/music-player-mobile.jpg)
[![Album queue with C.R.E.A.M. highlighted and a remove button for each song](../assets/screenshots/previews/music-queue-mobile-320.webp){ loading=lazy }](../assets/screenshots/music-queue-mobile.jpg)

</div>

[Music screenshot credits](../assets/screenshots/credits.md#music)

## Local lyrics

Put a UTF-8 file named `01 - Opening.lrc` next to `01 - Opening.flac` in your music library. Each timed line starts with a timestamp such as `[00:18.75]`. Open **Lyrics** in the player and select a line to jump to that part of the song.

Streamarr checks for a text saved by an administrator first, then the matching `.lrc` file, then the lyrics tag from the most recent audio scan. Use the refresh button in the lyrics panel after editing a sidecar. A tag change requires a file scan.

## Playing missing songs

If a selected Streamarr device already has a video open, choose **On this device** to leave that video alone. Choose the remote device to stop that specific video and play music there. You can also cancel without changing playback.

On an album without local files, **Listen** requests one song. When the server imports a full album for that request, the player adds the available tracks in disc order if you have left the queue unchanged.

With on-demand access enabled, Streamarr can search your [music indexers](../administration/indexers.md#music-searches) for the song or its album. It chooses a release compatible with a configured [download client](../administration/downloaders.md). Playback can begin when the selected track has been imported. A matching catalog entry alone does not guarantee a playable file.

If the title stays unavailable, check your permissions, the music categories on each indexer and the download client's access to the library directory.

## What's That Song?

While watching a movie or episode, select **Identify Song** in the video player. On smaller screens, open the **⋮** menu. Streamarr uses the audio in the server file at your playback position. It does not use your microphone.

The server extracts a short sample with FFmpeg and uses Shazam for recognition. A match can include the title, artist and album. If no match appears, try a section with less dialogue. If extraction fails, ask your administrator to check the [compute configuration](../administration/transcoding.md).

## Next Steps

- [Search](search.md) — find and import new music
- [Streaming & Playback](streaming.md) — the video player and Smart Play in detail
- [Favorites](favorites.md) — heart what you love
- [Lists & Collections](lists.md) — build your own playlists
