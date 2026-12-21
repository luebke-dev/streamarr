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
| Expand or collapse | Select the cover or title in the mini player. Use the down arrow to return to browsing. |
| Play next | While music is playing, use the queue action beside a song or album to play it next or append it. |
| Queue | Select another entry to jump there, or remove a track. The queue follows shuffle order. |
| Previous | Restarts the current song after three seconds. Press again to go back. |
| Shuffle and repeat | Shuffle upcoming songs or repeat one track or the full queue. The player remembers these settings. |
| Save | Select the plus in the player to save just the current song to Favorites. Use the list button to add it to a playlist. |
| Lyrics | Open the microphone icon to show available lyrics. Select a line in synchronized lyrics to seek to it. |
| Change device | Open the [device selector](devices.md) to choose a playback target. Supported Streamarr clients can receive a queue. |

To move a playing song, open the player’s device menu and choose another connected Streamarr client signed in to your account. The sending player pauses once the other device confirms playback of the same song at the expected position.

Pause on one device and open **Continue Listening** on another with the same account. Select the track to resume at its saved position. If the track belongs to an album, Streamarr rebuilds the queue from its available tracks.

If your connection drops during a song, the player tries to reconnect at the last playback position. Pausing, closing the player or starting another track cancels the retries.

### On a phone

The mini player stays above the navigation bar. Tap the cover to expand it. Open **Queue** to pick a different song or remove a track. The device icon sends your queue to another signed-in device.

<p>
  <a href="../../assets/screenshots/music-mobile.jpg"><img src="../../assets/screenshots/previews/music-mobile-320.webp" width="32%" loading="lazy" alt="Music library with the mini player above the navigation bar"></a>
  <a href="../../assets/screenshots/music-player-mobile.jpg"><img src="../../assets/screenshots/previews/music-player-mobile-320.webp" width="32%" loading="lazy" alt="Full-size cover and playback controls on a phone"></a>
  <a href="../../assets/screenshots/music-queue-mobile.jpg"><img src="../../assets/screenshots/previews/music-queue-mobile-320.webp" width="32%" loading="lazy" alt="Album queue with C.R.E.A.M. highlighted and a remove button for each song"></a>
</p>

[Music screenshot credits](../assets/screenshots/credits.md#music)

## Local lyrics

Put a UTF-8 file named `01 - Opening.lrc` next to `01 - Opening.flac` in your music library. Each timed line starts with a timestamp such as `[00:18.75]`. Open **Lyrics** in the player and select a line to jump to that part of the song.

Streamarr checks for a text saved by an administrator first, then the matching `.lrc` file, then the lyrics tag from the most recent audio scan. Use the refresh button in the lyrics panel after editing a sidecar. A tag change requires a file scan.

## Playing missing songs

With on-demand access enabled, Streamarr can search your [music indexers](../administration/indexers.md#music-searches) for the song or its album. It chooses a release compatible with a configured [download client](../administration/downloaders.md). Playback can begin when the selected track has been imported. A matching catalog entry alone does not guarantee a playable file.

If the title stays unavailable, check your permissions, the music categories on each indexer and the download client's access to the library directory.

## What's That Song?

When you're watching a movie or show and want to know what's playing in the background, open the video player's **Identify Song** action (on small screens it's in the **⋮** menu). The server analyzes the audio at your current playback position with Shazam and shows you the matched title, artist, and album — no microphone needed.

## Next Steps

- [Search](search.md) — find and import new music
- [Streaming & Playback](streaming.md) — the video player and Smart Play in detail
- [Favorites](favorites.md) — heart what you love
- [Lists & Collections](lists.md) — build your own playlists
