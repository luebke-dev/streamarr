---
description: Set up FFmpeg transcoding for Streamarr, select codecs and configure hardware acceleration for video playback.
---

# Transcoding

Open **Administration → Coordinator**. Set defaults for all hosts, then select a host to adjust its **Transcoding** task. A compatible source can play directly without a server GPU. [Game streaming](game-streaming.md) uses a separate encoder and settings.

## Direct play and transcoding

The server considers the client’s capabilities, source file, selected tracks and playback limits. A compatible file can play directly. The server can also repackage a compatible stream or convert incompatible tracks with FFmpeg.

[Coordinator](coordinator.md) starts each analysis or conversion in a [Docker container or Kubernetes Job](../getting-started/installation.md#transcoding). Keep at least one reachable host enabled for transcoding and one for file delivery. Media analysis can use another host with the same storage.

## Transcoding defaults

Expand **Transcoding defaults** at the top of the Coordinator page. The playback step of the setup wizard opens this section directly.

- Turn on **Enable transcoding** for files that need conversion. Set **Total concurrent transcodes** to cap work across all hosts. Zero removes the shared limit.
- Choose the video and audio codecs the server can offer, the highest output resolution and the audio bitrate. Leave **Maximum video bitrate** on **Automatic** or select a lower ceiling.
- Set CPU threads, quality, HLS segment length and the FFmpeg image here to give all hosts the same starting values.
- **Prefer compatible codecs when downloading** influences automatic release selection. **Shared preview cache** sets one budget for the timeline images on shared storage. Zero removes this storage limit.

Save the defaults before editing a host. [User and group restrictions](user-management.md) also apply. A group limit of zero concurrent transcodes blocks transcoding for that group.

## Automatic video bitrate

Streamarr bases the video budget on the resolution sent to the player. A 4K movie transcoded to 1080p gets the 1080p budget. For H.264 at up to 30 frames per second, the ceilings are 2 Mbit/s at 480p, 4 at 720p, 8 at 1080p, 16 at 1440p and 30 at 4K. Higher frame rates can raise these values by up to 50%. HEVC, VP9 and AV1 use lower budgets.

When the player has enough recent transfers from the same server, it estimates the available bandwidth without a separate speed test. Streamarr reserves room for audio and network overhead. A device limit or a manual ceiling can reduce the video budget further. An existing 6 Mbit/s setting stays in effect until you select **Automatic**.

Open **Stream info** to see the video ceiling. NVENC and software H.264 and HEVC encoders use fewer bits for simple scenes. Other encoders may use the budget as a target. Short bursts can exceed the displayed rate. Streamarr recalculates the budget when starting a transcode, including after a seek or track change. Direct playback leaves the file's bitrate unchanged.

## Rules for one host

Select a host, enable **Transcoding** under **Tasks**, then choose the GPU and the number of simultaneous conversions. Zero uses the runner's own limit. Expand **Host rules and FFmpeg**.

| Setting | Effect |
| --- | --- |
| Max resolution | Accept output up to 480p, 720p, 1080p, 1440p or 2160p (4K). The scheduler checks both dimensions and supports portrait video. |
| Video and audio codecs | Accept specific encoders from the server's allowed formats. H.265 includes HEVC. Copied tracks require no encoder. |
| CPU threads | Enter 0 to let FFmpeg decide, or choose 1–128. |
| Quality (CRF) | Choose 0–51. The default is 23. Lower values improve quality and usually increase bandwidth. The video ceiling still applies. With a ceiling, the lowest effective quality setting is 1. |
| HLS segment length | Choose 2–60 seconds. The default is 6 seconds. Shorter segments can reduce seek delays and increase request volume. |
| FFmpeg image | Leave empty to inherit the server setting. An empty server setting selects the release image pinned by Coordinator. For a custom conversion image use `lscr.io/linuxserver/ffmpeg` with an optional tag or SHA-256 digest. |

Clear a field to follow the defaults again. Resetting the rules clears only this host's format and FFmpeg overrides. Its GPU, roles and concurrency limit stay in place. Select **Save** before switching hosts. Changes apply when a new conversion starts. A seek or recovery that starts a replacement job checks the current rules again.

For example, set the shared limit to 4K. Give one CPU host a 1080p limit and allow only H.264. Leave a second GPU host available for 4K and HEVC. The CPU host can convert a 4K file to 1080p H.264. A 4K output needs the second host. If the output keeps the original size, Streamarr uses the source dimensions from the library. Unknown sizes require a host without a local resolution limit.

If playback cannot find a suitable host, check the selected tracks, active jobs and each host's output rules. At least one available host must accept all tracks that need encoding. After a host declines a job, the next eligible host applies its own FFmpeg settings.

## Hardware acceleration

Pass your GPU to Coordinator in [Docker or Kubernetes](coordinator.md#give-docker-access-to-a-gpu). In **Administration → Coordinator**, choose a host and review its detected codecs. Select automatic assignment, software processing or a particular device for transcoding. For example, reserve one GPU for gaming and use a second for video conversion. Allow space for HLS output in `/temp` and preview sheets in `/cache`.

Test with a file that actually needs conversion. Check the encoder used under **Active Sessions** and **Logs**. A file that direct plays does not exercise the hardware encoder.

### HDR conversion

Streamarr checks the first video track for PQ, HLG and Dolby Vision Profile 5. Profile 5 can lack the usual HDR color tags. During video transcoding the worker applies its Dolby Vision metadata with [FFmpeg's libplacebo filter](https://ffmpeg.org/ffmpeg-filters.html#libplacebo) before adding borders or subtitles. The resulting SDR video uses BT.709.

For Profile 5, use the bundled FFmpeg image or a compatible build with libplacebo and Vulkan. On NVIDIA, Coordinator requests the graphics driver for these conversions in addition to the video encoder. Software Vulkan can be too slow for real-time playback. If a custom image fails, clear the image override and start a new playback session.

## Trickplay

Timeline thumbnails are available for both movies and episodes. The server can start generation for a direct playback or a transcode. Completed sheets are cached by source file so subsequent sessions can reuse them. A partial set from an interrupted job is generated again.

If the [player](../user-guide/streaming.md#player-controls) can seek but shows no thumbnails, check that the runtime can start the thumbnail job and read the source path, then check cache space and permissions. Video playback can work before preview generation finishes.

## Monitoring sessions and logs

Use [Active Sessions](dashboard.md#active-playbacks) for playback details and [Logs](monitoring.md#logs) for a specific FFmpeg session. Check running sessions before [cleaning temporary files](maintenance.md#storage-cleanup).

## Automatic intro detection

Episode analysis can compare audio fingerprints across a season. Movie credits and episode markers are separate from chapter and thumbnail generation. The [player settings](../user-guide/settings.md#playback) determine how a detected segment is used. Missing markers can reflect insufficient matching material or an analysis failure.

The worker requests audio fingerprints from a host with **Media analysis** enabled. A separate worker uses Chromaprint from the Coordinator image. Use `POST /api/media/seasons/{season_id}/detect-markers` to request season analysis or `POST /api/media/{media_id}/detect-credits` for movie credits as an administrator. Check task status before requesting another analysis.

The play response includes a single `markers` array. The player fetches the same array from `GET /api/media/{media_id}/markers` when analysis finishes later. Each entry has a type (`marker_type`), a start and end in seconds (`start`, `end`) and an optional `label`. The timeline and skip controls use the same entries.
