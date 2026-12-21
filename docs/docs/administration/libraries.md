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

For video, open **Administration → Requests and reports → Rules**. Review the [import mode](acquisition.md#inspect-and-recover-files) before changing retention settings. Files registered in place still depend on the download folder. A hardlink requires both paths to be on the same filesystem to avoid a copy.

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

## Scanning and metadata refresh

1. Check that the **worker** sees the same mounted path as the API. In Compose, use paths such as `/library/movies`, [`/library/music`](../user-guide/music.md#organize-files) and [`/library/books`](../user-guide/books.md#audiobooks).
2. Run the initial scan from the [setup review](../getting-started/quick-start.md), or open **Tasks** for library scans after setup. An administrator can also start a scan with `POST /api/libraries/{library_guid}/scan`. Use the library GUID, not its name.
3. Check the [dashboard](dashboard.md#media-catalog) for items with files. If a file is present but its artwork or cast is missing, check [Metadata](plugins.md) and try the title’s **Refresh Metadata** action where available.

Use **Settings → Automation** for real-time folder monitoring and scan intervals. See [Maintenance](maintenance.md) for running and inspecting tasks.

## Per-library access

Use **Library Access → Allowed Libraries** on a group to give members access. You can override access for one user. See [Users and groups](user-management.md) for parental controls and quality limits.
