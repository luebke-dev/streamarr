---
description: Manage indexers, download queues and media requests from the Streamarr administration area.
---

# Requests and acquisition

Open **Requests and reports** in the library drawer. Everyone can see their own conversations and the calendar for their libraries. Administrators can review all conversations, see missing titles and potential upgrades, restore archived files and configure rules.

## Choose a playback policy

Set **On-demand downloads** in the existing library settings. The switch applies to the whole library. A series uses the setting for shows.

| When someone presses Play | Result |
| --- | --- |
| The client has a completed offline copy | The player prefers the local copy. |
| A server file exists or a download is running | Streamarr plays the file or follows the current download. |
| The title is missing and on-demand downloads are enabled | The existing playback search runs. A new request is unavailable. |
| The title is missing and on-demand downloads are disabled | The detail page offers a request. For shows this targets the selected episode. |

A report about incorrect content, audio, subtitles or quality creates a review thread. Reporting leaves the media files and releases in place.

## Review a request

Users can choose Auto, HD or 4K for video. Each explicit 4K request has its own automatic approval group list. Auto follows the configured quality profile and may select UHD. Use a profile that excludes UHD if those releases should never be selected automatically.

By default, requests from regular users require review. Under **Rules**, set the rolling window, movie and episode limits, and optional group or user overrides. Zero means unlimited. Personal limits win, otherwise the most generous matching group applies. Declined and withdrawn requests do not count. An administrator can add a comment when accepting or declining. If no suitable release or downloader is available, review the waiting request and retry approval after fixing the cause.

## Automate a library

- Open **Acquisition** on a movie or series to enable monitoring. Series modes include all, future, missing, existing, first season, latest season, pilot and off. Specials are optional. Future uses the date the setting was saved.
- For daily shows, releases can match the episode air date. For anime, the absolute episode number takes precedence over the configured offset. A mapping such as `{"1x3":[1,2]}` maps scene release S01E03 to library episode S01E02.
- For movie collections, configure the TMDb collection builder under **Smart Collections**. Opt into automatic import and monitoring in the filters. Each run resolves up to 25 additional TMDb entries. Turning off the rule stops additions. Already monitored movies can be disabled on their individual detail pages.
- The six-hour reconciliation task considers up to 25 missing, released titles under explicit management per run. Existing manual and imported flags alone do not enable this task.
- Metadata rules attach computed tags and select the standard or favorites quality profile. When multiple rules match, the last explicit profile choice wins. Configure custom formats inside the existing quality profile editor. Separate alternative, case-insensitive substrings with `|`. A required format excludes nonmatches. Quality rank and revision take precedence over the adjusted score.
- Torrent and Usenet delay values are minutes from publication, falling back to the stored creation time. The scheduler checks deferred work every five minutes. Direct playback bypasses the delay.

## Inspect and recover files

The calendar covers 31 days from the selected date. Missing media excludes active downloads. Upgrades are calculated from releases already known to the server. Open the corresponding detail page to inspect the ranking, matching formats and history. Search and replacement history is recorded from installation onward.

For manual import, open the exact movie or episode, select **Acquisition**, and enter a server file path under a configured storage root. The video must pass the media probe. The file stays at its current location.

The default automated import mode registers files in place. Library mode moves files after copying. Hardlink mode preserves the source and falls back to copying across filesystems. It applies to video imports, including files still needed for seeding.

On upgrade, Streamarr keeps a recoverable old file beside its original path. Restore refuses to overwrite a file. Shared multi-episode files are protected from removal while another episode references them. The trash consumes storage and depends on the underlying directory remaining available.
