---
description: Enable Streamarr libraries, map server folders, choose metadata providers and control file naming and on-demand downloads.
---

# Libraries

Streamarr has one built-in library per media type. Choose **Movies**, **Shows**, **Games**, **Music** or **Books** under **Administration → Libraries**. Audiobooks share the Books library. You can enable an existing library and set its path without creating a new one.

## Enabling a library

1. Select the media type under **Administration → Libraries**. During initial setup, use the **Libraries** step.
2. Check the directory inside the backend container, such as `/library/movies`. Mount the matching volume in Docker Compose or Kubernetes before scanning.
3. Turn on the switch for the chosen library, for example **Enable Movie Library**, and select **Save Settings**. The setup wizard offers to scan active libraries at the end.

You can disable a library again without deleting its files or configuration. Changing the path changes the scan root and does not move files.

## Library settings

### Library Configuration

| Setting | Description | Available for |
|---------|-------------|---------------|
| **Library Path** | Absolute path to media file storage | All |
| **Enable On-Demand Downloads** | [Smart Play](../user-guide/streaming.md#smart-play) can fetch missing files if the user has permission. | Movies, Shows, Music |
| **Enable Prefetch Downloads** | Allow Streamarr to fetch the next episode during playback. | Shows |
| **Hide Season 0 (Specials)** | Globally hides specials/extras | Shows |
| **Allowed Languages** | Preferred release languages. Leave empty to allow all. | Movies, Shows |
| **Allowed Platforms** | Show the chosen platforms. Leave empty to show all. | Games |

!!! tip "Games libraries and retro ROMs"
    A games library can hold both PC titles and console ROMs. Console ROMs are laid out one directory per system, and some systems additionally need a BIOS image. See [Retro Game Streaming](game-streaming.md) for the expected folder structure, the supported platforms, and the required BIOS files.

### Clean up after the last favorite is removed

This option is off in every library by default. In **Administration → Libraries**, select a library and turn it on to choose a grace period of 1 to 3,650 days. The initial suggestion is 30 days. Save the settings to apply them.

Only files present when the last account removes a favorite enter the queue. An existing collection of unfavorited media is never swept into it. A series, album or artist favorite also protects the files underneath it. Adding a favorite again cancels the corresponding pending removals. Turning off this option clears the library's pending removals.

- **Only remove files available to download again** is on by default. Streamarr looks for the original release on the same indexer, checks its download link and the matching downloader, and requires a reported seeder for torrents. Missing provenance, timeouts, blocked links and unavailable downloaders keep the file in place. A fresh listing cannot guarantee a successful future download.
- **Include manually added media files** is off by default. With both options on, files without a known original release remain protected. Turning off the download check can permanently remove your only copy. Keep a separate backup.

Storage maintenance checks due files every six hours. Active playback, a new favorite, another protected reference or a changed file prevents deletion. Cleanup removes only the registered media file. The catalog entry, artwork, playback history, markers, audio fingerprints, trickplay previews and neighboring files are preserved. Save files and launcher installations are outside its scope.

### Naming Conventions

Choose how Streamarr names imported folders and files. Select the help icon by a template field to open **Available Variables**. The options depend on the library. They can include the title, release year, external IDs, episode numbers, resolution, codecs, HDR format, source and release group.

=== "Movies (defaults)"

    - **Folder**: `{movie_title} ({movie_year})`
    - **File**: `{movie_title} ({movie_year})`

=== "Shows (defaults)"

    - **Series Folder**: `{series_title} ({series_year})`
    - **Season Folder**: `Season {season_number_2}`
    - **Episode File**: `{series_title} - S{season_number_2}E{episode_number_2} - {episode_title}`

Use **Replace Illegal Characters** and **Colon Replacement** to control which characters appear in filenames. Select **Show Preview** to check an example path before saving. **Reset to Defaults** restores the built-in templates.

Templates apply when an import creates a file in the library. If a value is missing, Streamarr drops its group. For example, `{series_title} [{resolution}]` becomes the series title alone if the resolution is unknown.

### Import location

For video, open **Administration → Settings → Automation → Requests and imports**. Review the [import mode](acquisition.md#inspect-and-recover-files) before changing retention settings. Files registered in place still depend on the download folder. A hardlink requires both paths to be on the same filesystem to avoid a copy.

### Download Scoring Rules

For movies and shows, Streamarr ranks matching [indexer results](indexers.md) by score. Review these settings when an unexpected release wins.

- Assign points for **Resolution**, **Source**, **Video Codec** and **Audio Codec**.
- Under **Bonus Points**, adjust HDR, Dolby Vision, Remux, PROPER, REPACK and the trusted group bonus.
- Add preferred names to **Trusted Release Groups**. Use **Blocked Release Groups** to exclude releases.
- In **Language Scoring**, check the bonus or penalty against the library’s allowed languages.

**Reset to Defaults** restores the built-in scoring configuration.

### Quality Profile

All five libraries have a **Standard** profile. Set **Favorites** for a different order on favorited items. Without an override, favorites use the standard profile.

Order allowed qualities from lowest at the top to highest at the bottom. The choices depend on the media type. For example, music can use MP3 and lossless options. To look for better files after a download, enable **Allow upgrades to better releases** and set the cutoff. Upgrades stop when the file reaches that quality.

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
