---
description: Set up FFmpeg transcoding for Streamarr, select codecs and configure hardware acceleration for video playback.
---

# Transcoding

Open **Administration → Transcoding** for media conversion settings. A compatible source can play directly without a server GPU. [Game streaming](game-streaming.md) uses a separate encoder and settings.

## Direct play and transcoding

The server considers the client’s capabilities, source file, selected tracks and playback limits. A compatible file can play directly. The server can also repackage a compatible stream or convert incompatible tracks with FFmpeg.

Check the runtime before enabling conversion.

- **Docker Compose** uses separate FFmpeg containers. Follow the [transcoding override instructions](../getting-started/installation.md#transcoding) for the Docker socket, group and absolute host paths. The base Compose installation does not grant this access.
- **Kubernetes** uses short-lived Jobs. Check the [Helm deployment](../deployment/overview.md#kubernetes-helm), service account permissions, mounted volumes and resource requests.

Use an FFmpeg image supported by your runtime. Verify that `ffmpeg` and `ffprobe` are available and the selected encoder is included.

## Settings

| Section | Setting | Notes |
|---------|---------|-------|
| General | **Enable transcoding** | Master switch. When off, only directly compatible files can be played. |
| General | **FFmpeg Docker Image** | Image used for transcode, probe, and trickplay containers. |
| General | **Temporary Directory** | Where HLS segments and trickplay sprites are written. Needs disk space. |
| Video | **Allowed Video Codecs** | H.264, H.265/HEVC, AV1, VP9. The actual codec is negotiated with the client; H.264 is the compatibility baseline. |
| Video | **Maximum Resolution** | 480p up to 2160p (4K). |
| Video | **Default Video Bitrate** | Fixed bitrate; leave empty for CRF mode. |
| Video | **CRF Value** | 0–51, default 23. Recommended 18–28. Ignored when a bitrate is set. |
| Audio | **Allowed Audio Codecs** | AAC, Opus, MP3. |
| Audio | **Default Audio Bitrate** | 128k is fine for most content, 256k+ for music. |
| Performance | **Enable hardware acceleration** | See below. |
| Performance | **Threads** | 0 = FFmpeg decides. |
| Performance | **Prefer compatible codecs for downloads** | Makes automatic release selection favor codecs your users can direct-play. |
| Performance | **HLS Segment Duration** | 2–15 s, default 6. Shorter = faster seeking, more overhead. |

Per-user and per-group limits — **Max Concurrent Streams**, **Max Concurrent Transcodings** (0 = no transcoding allowed), and video/audio quality caps — are set on groups, see [Users & Groups](user-management.md). A server-wide concurrent-transcode cap also exists (`transcoding.max_concurrent_transcodes`, 0 = unlimited, settings API only); when it is reached, players show "Server transcoding capacity reached".

## Hardware acceleration

Turn on **Enable hardware acceleration** and check the device setting. Choose a GPU that the runtime can access and that supports the target codec. Linux render nodes can be used for VA-API or QSV. An NVIDIA worker needs access to its NVIDIA devices and a compatible encoder. Setting `ENABLE_HARDWARE_ACCEL=false` disables the Docker acceleration path.

Test with a file that actually needs conversion. Check the encoder used under **Active Sessions** and **Logs**. A file that direct plays does not exercise the hardware encoder.

## Trickplay

Timeline thumbnails are available for both movies and episodes. The server can start generation for a direct playback or a transcode. Completed sheets are cached by source file so subsequent sessions can reuse them. A partial set from an interrupted job is generated again.

If the [player](../user-guide/streaming.md#player-controls) can seek but shows no thumbnails, check that the runtime can start the thumbnail job and read the source path, then check cache space and permissions. Video playback can work before preview generation finishes.

## Monitoring sessions and logs

Use [Active Sessions](dashboard.md#active-playbacks) for playback details and [Logs](monitoring.md#logs) for a specific FFmpeg session. Check running sessions before [cleaning temporary files](maintenance.md#storage-cleanup).

## Automatic intro detection

Episode analysis can compare audio fingerprints across a season. Movie credits and episode markers are separate from chapter and thumbnail generation. The [player settings](../user-guide/settings.md#playback) determine how a detected segment is used. Missing markers can reflect insufficient matching material or an analysis failure.

The worker uses a fingerprint image for Chromaprint. A custom installation can set `CHROMAPRINT_IMAGE` on the worker. From the repository root, you can build a local image.

```bash
docker build --target fingerprint -f images/ffmpeg/Containerfile -t streamarr-fingerprint:local images/ffmpeg
```

Make the image available to the worker’s runtime and point `CHROMAPRINT_IMAGE` at that tag. Use `POST /api/media/seasons/{season_id}/detect-markers` to request season analysis or `POST /api/media/{media_id}/detect-credits` for movie credits as an administrator. Check task status before requesting another analysis.
