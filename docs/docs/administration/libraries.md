---
description: Enable Streamarr libraries, map server folders, choose metadata providers and control file naming and on-demand downloads.
---

# Libraries

Streamarr has one built-in library per media type. Choose **Movies**, **Shows**, **Games**, **Music** or **Books** under **Administration → Libraries**. Audiobooks share the Books library. You can enable an existing library and set its path without creating a new one.

## Enabling a library

1. Select the media type under **Administration → Libraries**. During initial setup, use the **Libraries** step.
2. Check the directory inside the backend container, such as `/library/movies`. Mount the matching volume in Docker Compose or Kubernetes before scanning.
3. In **General**, turn on **Enable library** and select **Save**. The setup wizard offers to scan active libraries at the end.

You can disable a library again without deleting its files or configuration. Changing the path changes the scan root and does not move files.

## Library settings

Choose a tab at the top or use the section menu on a narrow screen. A dot marks a section with unsaved edits. You can switch sections in the same library without losing drafts. **Save** and **Discard** apply to the current form only. [Poster switches](smart-collections.md#poster-overlays) save immediately.

### General

| Setting | What it controls | Libraries |
|---------|------------------|-----------|
| **Library path** | Absolute path to the folder on the server | All |
| **Download on demand** | [Smart Play](../user-guide/streaming.md#smart-play) can fetch missing files if the user has permission. | Movies, Shows, Music |
| **Prefetch next episode** | Fetch the next episode during playback. | Shows |
| **Hide season 0 (specials)** | Hide specials and extras for everyone. | Shows |
| **Allowed languages** | Limit release languages. Leave empty to allow all. | Movies, Shows |
| **Visible platforms** | Choose which platforms appear in the library’s platform row. Leave empty to show all. | Games |

Open **Cards & overlays** to configure [posters and Continue cards](smart-collections.md#poster-overlays) separately. Books and audiobooks have separate poster settings. For games, **Game checks → Inspect library** checks files, launch profiles and emulator mappings without launching a game.

!!! tip "Games libraries and retro ROMs"
    A games library can hold both PC titles and console ROMs. Console ROMs are laid out one directory per system, and some systems additionally need a BIOS image. See [Retro Game Streaming](game-streaming.md) for the expected folder structure, the supported platforms, and the required BIOS files.

### Cleanup

In **Cleanup**, turn on **Clean up after the last favorite is removed** to choose a grace period of 1 to 3,650 days. Cleanup starts disabled for each library. The editor suggests 30 days. Select **Save** to apply the policy.

Only files present when the last account removes a favorite enter the queue. An existing collection of unfavorited media is never swept into it. A series, album or artist favorite also protects the files underneath it. Adding a favorite again cancels the corresponding pending removals. Turning off this option clears the library's pending removals.

- **Only remove files available to download again** is on by default. Streamarr looks for the original release on the same indexer, checks its download link and the matching downloader, and requires a reported seeder for torrents. Missing provenance, timeouts, blocked links and unavailable downloaders keep the file in place. A fresh listing cannot guarantee a successful future download.
- **Include manually added media files** is off by default. With both options on, files without a known original release remain protected. Turning off the download check can permanently remove your only copy. Keep a separate backup.

Storage maintenance checks due files every six hours. Active playback, a new favorite, another protected reference or a changed file prevents deletion. Cleanup removes only the registered media file. The catalog entry, artwork, playback history, markers, audio fingerprints, trickplay previews and neighboring files are preserved. Save files and launcher installations are outside its scope.

### Optimize favorites

Open the movie or series library and select **Optimize favorites**. This background task is off by default. Enabling it includes new and existing favorites from all users, including files added by hand. A favorite series includes its episodes. Make sure a Coordinator can process video and the worker has enough temporary space for a second copy.

1. Choose a **Target codec** and **Maximum resolution**. Keep the original values if you only want to remove tracks. Streamarr prefers a matching release during automatic selection. When upgrades are permitted, it checks for a suitable release before encoding an existing file.
2. Set **Minimum video savings**. Streamarr estimates the savings on longer videos before encoding, then checks the result against the threshold. For example, with 15% selected, a 10 GB video must shrink to 8.5 GB or less. Video that cannot be safely converted, such as HDR, can still qualify for track removal.
3. Choose the audio languages to keep. Leaving the selection empty or finding no match preserves all audio. Streamarr also keeps unidentified languages and audio descriptions. For embedded subtitles, keep all, keep selected languages, or remove all. Language filtering preserves forced subtitles and unidentified languages. **Remove all** includes forced subtitles. Separate subtitle files stay in place. Track removal can save space even when a video conversion would miss the threshold.
4. Choose how many days to keep originals. Streamarr checks the output before replacing an idle file. The original still uses disk space during the recovery period. Use [File history](acquisition.md#inspect-and-recover-files) to restore it.
5. Turn on **Allow future releases in the target codec** if a qualifying release should later replace a locally encoded video. The automatic upgrade policy and quality profile must also allow the change.

### File names

Choose how Streamarr names imported folders and files. Select the braces beside a template to insert a variable at the cursor. The options depend on the library. They can include the title, release year, external IDs, episode numbers, resolution, codecs, HDR format, source and release group.

=== "Movies (defaults)"

    - **Folder**: `{movie_title} ({movie_year})`
    - **File**: `{movie_title} ({movie_year})`

=== "Shows (defaults)"

    - **Series Folder**: `{series_title} ({series_year})`
    - **Season Folder**: `Season {season_number_2}`
    - **Episode File**: `{series_title} - S{season_number_2}E{episode_number_2} - {episode_title}`

Use **Replace illegal characters** and **Colon replacement** to control which characters appear in file names. **Preview** updates as you type. **Default templates** restores the built-in values in the form. Select **Save** to apply them.

Templates apply when an import creates a file in the library. If a value is missing, Streamarr drops its group. For example, `{series_title} [{resolution}]` becomes the series title alone if the resolution is unknown.

### Import location

For video, open **Administration → Settings → Automation → Requests and imports**. Review the [import mode](acquisition.md#inspect-and-recover-files) before changing retention settings. Files registered in place still depend on the download folder. A hardlink requires both paths to be on the same filesystem to avoid a copy.

### Quality

All five libraries have a **Standard** profile. Set **Favorites** for a different order on favorited items. Without an override, favorites use the saved standard profile. You can draft changes to both profiles and save them separately.

Open **Allowed qualities and order** to enable qualities and move them with the arrows. Highest priority comes last. For example, music can use MP3 and lossless options. To look for better files after a download, enable **Allow upgrades to better releases** and set **Target quality**. Upgrades stop when the file reaches that quality.

Expand **Formats and delays** for score thresholds, waiting times and [custom formats](acquisition.md). **Use standard profile** removes the favorites override after confirmation.

### Scoring

For movies and shows, Streamarr scores matching [indexer results](indexers.md). Expand a category to adjust individual weights from 0 to 100.

- Assign points for **Resolution**, **Source**, **Video codec** and **Audio codec**.
- Under **Bonus points**, adjust HDR, Dolby Vision, PROPER, REPACK and the trusted group bonus. Movies also offer Remux.
- Under **Release groups**, enter a group name and press Enter to add it to **Trusted groups** or **Blocked groups**.
- Under **Language**, adjust the language bonus or penalty.

**Restore defaults** replaces the saved scores and group lists after confirmation.

## Organize files on disk

### Music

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

#### Lyrics

Put a UTF-8 file named `01 - Opening.lrc` next to `01 - Opening.flac`. Start each timed line with a timestamp such as `[00:18.75]`.

Streamarr checks for lyrics saved by an administrator first, then the matching `.lrc` file, then the lyrics tag from the most recent audio scan. Refresh the [lyrics panel](../user-guide/music.md#local-lyrics) after editing a sidecar. Scan the files again after changing tags.

### Books and audiobooks

The scanner groups files by their parent folder. Give each title its own folder and keep the audio and ebook editions separate. A folder containing audio files is classified as an audiobook.

With the default Docker Compose paths, a library could look like this.

```text
data/library/books/
├── The Time Machine/
│   └── The Time Machine.epub
├── The Time Machine (Audio)/
│   └── The Time Machine.m4b
└── The Secret Garden/
    ├── 01.mp3
    └── 02.mp3
```

Use `/library/books` in the Books library settings and run a scan. The path must be visible inside the server container.

Number audio files in playback order. Each file becomes a track in the [audiobook queue](../user-guide/books.md#audiobooks).

## Scanning and metadata refresh

1. Check that the **worker** sees the same mounted path as the API. In Compose, use paths such as `/library/movies`, [`/library/music`](#music) and [`/library/books`](#books-and-audiobooks).
2. Run the initial scan from the [setup review](../getting-started/quick-start.md), or open **Tasks** for library scans after setup. An administrator can also start a scan with `POST /api/libraries/{library_guid}/scan`. Use the library GUID, not its name.
3. Check the [dashboard](dashboard.md#media-catalog) for items with files. If a file is present but its artwork or cast is missing, check [Metadata](plugins.md) and try the title’s **Refresh Metadata** action where available.

Use **Settings → Automation** for real-time folder monitoring and scan intervals. See [Maintenance](maintenance.md) for running and inspecting tasks.

## Per-library access

Use **Library Access → Allowed Libraries** on a group to give members access. You can override access for one user. See [Users and groups](user-management.md) for parental controls and quality limits.
