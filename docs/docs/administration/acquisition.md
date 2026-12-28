---
description: Manage indexers, download queues and media requests from the Streamarr administration area.
---

# Requests and issues

Use **Administration → Requests** to approve or decline missing titles. Open **Administration → Issues** to investigate playback problems, reply to the reporter or mark a problem resolved. Each page loads its own records and conversation history. The name of a title opens its details.

Users can follow their own threads under **Settings → My requests** and **Settings → My issues**. Both pages support replies and withdrawal of open items.

## Choose a playback policy

Turn on **Download on demand** in **General** for [Movies, Shows or Music](libraries.md). The switch applies to the whole library. Check account limits as well. A series uses the setting for Shows.

| When someone presses Play | Result |
| --- | --- |
| The client has a completed offline copy | The player prefers the local copy. |
| A server file exists or a download is running | Streamarr plays the file or follows the current download. |
| The title is missing and on-demand downloads are enabled | The player searches on demand. A user can follow a title with no matching release yet. |
| The title is missing and on-demand downloads are disabled | The detail page offers a request. For shows this targets the selected episode. |

## Availability alerts

**Notify when available** creates a personal entry under **My requests**. It follows the request quota and appears in the administration list as **Watching**. It needs no approval. Users can withdraw it.

Enable RSS sync and configure an RSS-capable indexer to check new releases in the background. A feed entry triggers the usual search for the specific title or episode. The first matching release with a usable link sends a personal notification through the requests channel. A file import changes the entry to **Available**. Search results can also trigger the alert without an RSS feed.

An alert alone never queues a transfer. Playing the title starts an on-demand download when allowed. For monitored favorites, the existing automatic download and quality upgrade settings still apply. A favorite and an alert for the same episode share one search.

## Review a request

Open **Administration → Settings → Automation → Requests and imports**. By default, regular users need approval. Select groups for automatic approval, set a rolling window and specify movie and episode limits. Zero means unlimited. Personal limits take precedence over group limits. If several groups match, the most generous limit applies. Declined and withdrawn requests do not count.

The server evaluates the current quality profile and matching rules when it selects a release. A requester cannot override them. If automatic acquisition fails, check the waiting request and retry approval after fixing the cause.

## Handle playback issues

In **Administration → Settings → Automation → Automatic actions for issues**, choose a rule for each problem type. The options cover incorrect content, language, image quality, sound, damaged files, subtitles and other issues. They apply to new reports about movies and episodes.

| Action | Result |
| --- | --- |
| Review manually (default) | An administrator gets a notification and can reply or resolve the issue. |
| Find an alternative | Show an administrator the highest-ranked eligible alternative for review. |
| Download another release | Queue an additional version using the normal profile. After import, an administrator checks the result and resolves the issue. |

An alternative must differ from the releases already associated with the files. If the source is unknown, the search fails, or no suitable release is available, the issue returns to manual review. Streamarr keeps existing files and leaves the original release eligible for future use. Cancelling an issue stops a pending search from starting a download. It does not remove a download already in the queue.

## Notifications

Administrators receive notifications when someone needs to review a request or issue. Users receive updates to their own threads. Android uses four independently adjustable notification channels. Open Android system settings for Streamarr to mute **My requests**, **My issues**, **Requests – Administration** or **Issues – Administration**. The two administration channels are created for administrators. Firebase wakes registered devices to retrieve notices from the server. Connected apps also listen for inbox updates over WebSocket.

## Automate a library

- Open **Acquisition** on a movie or series to enable monitoring. Series modes include all, future, missing, existing, first season, latest season, pilot and off. Specials are optional. Future uses the date the setting was saved.
- For daily shows, releases can match the episode air date. For anime, the absolute episode number takes precedence over the configured offset. A mapping such as `{"1x3":[1,2]}` maps scene release S01E03 to library episode S01E02.
- For movie collections, configure the TMDb collection builder under **Smart Collections**. Opt into automatic import and monitoring in the filters. Each run resolves up to 25 additional TMDb entries. Turning off the rule stops additions. Already monitored movies can be disabled on their individual detail pages.
- The six-hour reconciliation task considers up to 25 missing, released titles under explicit management per run. Existing manual and imported flags alone do not enable this task.
- Metadata rules attach computed tags and select the standard or favorites quality profile. When multiple rules match, the last explicit profile choice wins. Configure custom formats inside the existing quality profile editor. Separate alternative, case-insensitive substrings with `|`. A required format excludes nonmatches. Quality rank and revision take precedence over the adjusted score.
- Torrent and Usenet delay values are minutes from publication, falling back to the stored creation time. The scheduler checks deferred work every five minutes. Direct playback bypasses the delay.

## Inspect and recover files

In [Search](../user-guide/search.md#the-filter-bar), choose **Availability → Favorites with missing files** to find gaps in your own collection. Follow running upgrades under **Downloads**. On a title’s detail page, use **Acquisition** to review release ranking, searches and requests.

Administrators can open **More → File history** on a title’s detail page. **Events** shows recorded downloads, imports, conversions, replacements, restores and removals, newest first. Opening a series or album also includes episodes or tracks. A scan can report a missing file without knowing why it disappeared. Earlier jobs may have only a file name or a queue record.

Select **Restorable** to see available copies. Check the episode, file name and recovery deadline, then choose **Restore** and confirm. Streamarr checks that the copy belongs to the selected title. Both the history and restore actions require administrator access.

For manual import, open the exact movie or episode, select **Acquisition**, and enter a server file path under a configured storage root. The video must pass the media probe. The file stays at its current location.

Choose the import mode under **Settings → Automation → Requests and imports** before changing download retention.

| Mode | What happens to a video file |
| --- | --- |
| `register` (default) | Register the existing path. Removing the completed download can remove the playable file. |
| `library` | Copy to the library under the configured name, then remove the source after a successful transfer. |
| `hardlink` | Preserve the source for seeding. Use a hardlink where possible and copy across filesystems. |

When an upgrade replaces a file, Streamarr keeps the previous copy beside its original path. Restoring it requires that path to be free. A file shared by multiple episodes stays in place while another episode references it.

When [favorite optimization](libraries.md#optimize-favorites) replaces a file, restoring the original swaps it back in place of the verified optimized copy. Streamarr skips that file during future optimization. All recovery copies occupy space on the original filesystem.
