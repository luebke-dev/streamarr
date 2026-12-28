---
description: Test music and trailer imports with generated files, check track identity and handle incomplete transfers.
---

# Music and trailer import checks

A successful transfer says very little about which song arrived, which
version a trailer belongs to or whether the last segment is present.
[Issue #53](https://github.com/luebke-dev/streamarr/issues/53) evaluates
yt-dlp on generated media. Streamarr keeps yt-dlp out of the server image.
The changes to matching, metadata requests and trailer identity also apply
to the existing importers.

## Reproduce the transport checks

Use a disposable Linux development machine with Python 3.11 or later,
a merged `/usr`, Bubblewrap, OpenSSL 3, FFmpeg and ffprobe. The FFmpeg
build needs the sine and test pattern generators, libx264, AAC, FLAC
and libopus. Obtain the [2026.12.12 wheel](https://pypi.org/project/yt-dlp/2026.12.12/#files)
as a file. Run this from the repository root, with the path to your copy.

```bash
python3 -I -S tools/quality/yt_dlp_fixtures.py /path/to/yt_dlp-2026.12.12-py3-none-any.whl
```

The check verifies the wheel digest twice. It creates a private network
namespace with a loopback HTTPS server, a temporary certificate, generated
12-second fixtures and temporary storage. It takes no media URL, external
account or library path. It prints one JSON record per case. Check the
exit status before comparing results. A missing HLS fragment and a page
without media must both fail to import.

The [original measurements](https://github.com/luebke-dev/streamarr/issues/53#issuecomment-8139777929)
used three runs per format. Runtimes and memory use vary across machines.

| Group | Successful runs | Median wall time per format | Median peak RSS per format |
| --- | ---: | ---: | ---: |
| FLAC, M4A, Opus, HTML audio | 12 / 12 | 0.500–0.526 s | 62.71–63.59 MiB |
| MP4, HTML video, HLS, DASH | 12 / 12 | 0.500–0.920 s | 62.82–72.68 MiB |

Direct files matched the originals byte for byte. All four video cases
retained 288 frames. HLS added 1,024 leading audio samples. DASH lost
the German audio label. Copying the streams into a new container with the
known label restored it. An incomplete HLS job could report success at
240 frames with default settings. A damaged FLAC still declared its full
duration. Both need independent validation.

## Match the recording before import

Use the selected MusicBrainz edition and its track list. Search once for
the album, then fill specific gaps. Compare each result with the intended
artist, album, title, version, disc, position and duration. An identifier
only helps if it comes from the source. Tags written by a transfer tool
from the desired result cannot confirm its own match.

In the search experiment, six synthetic candidates included a live track
in first place. A flat search returned titles and IDs. A structured search
returned artist, album and duration for all six. Only the third result fit
the studio track. A separate pair tied. Streamarr holds ambiguous downloads
for review and leaves existing local files in place. A replacement needs a
specific upgrade request, a passing quality rule and matching measured quality.

* `MUSICBRAINZ_TRACKID` identifies a recording. `MUSICBRAINZ_RELEASETRACKID`
  identifies the track on an edition. Check the
  [Picard field mapping](https://picard-docs.musicbrainz.org/en/latest/appendices/tag_mapping.html)
  when adding a container format.
* The existing [release lookup](https://musicbrainz.org/doc/MusicBrainz_API)
  includes credited artist IDs and the recording's ISRCs. Compare these with
  original file tags where available. If two tag names, an audio stream and
  its container, or the file and catalog disagree about the recording, hold
  the file for review. Avoid a separate request per search candidate.
* The Coordinator decodes the audio through to the end and compares the sample
  duration with the probe. An unavailable analysis host defers receipt processing.
  The importer checks the file identity again and resolves overlapping album
  and song jobs under a shared catalog lock.
* The API and workers share a Redis budget and coalesce concurrent identical
  MusicBrainz requests. If coordination fails they defer external requests.
  Respect [MusicBrainz's per-IP limit](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting)
  across deployments that share a public address. Separate Redis instances
  cannot coordinate that address.

Run `tests/music/test_recording_evidence.py`, `tests/music/test_musicbrainz_limits.py`
and `tests/api/test_trailers_api.py` in the [server test environment](overview.md).
These tests use generated audio, mock metadata and local records.

## Check the integrated downloader

[Streamarr YouTube](../administration/downloaders.md#music-and-trailers-from-youtube)
runs in its own container. Its Rust service owns the signed API, persistent
queue, network policy and output directory. The pinned Python extractor
works over pipes without sockets. The production extractor can use the
bundled JavaScript runtime. Third-party plugins, browser credentials and
automatic extractor updates stay disabled.

For a recording, Streamarr compares the YouTube Music result with the
catalog entry and independently inspects the chosen video. Conflicting
artist credits, versions or durations disqualify the candidate. A single
valid release enters the regular quality comparison. Provider failures
leave the indexer results available. The downloader rechecks the selected
metadata fingerprint on transfer. Expiring delivery URLs stay in memory.

For a trailer, TMDB's title response includes video metadata. Streamarr
records the parent, video ID, type, language and cut. The detail page
loads the metadata and playback state. Its play request takes no URL.
A new transfer uses a unique reservation per variant. A verified
attachment uses the regular short-lived stream token and access checks.
The attachment cannot satisfy movie availability, replace an episode
or advance resume history.

Run the fixture suite from `services/downloaders/ytdlp` with FFmpeg,
libseccomp and a Python environment containing the pinned wheels.

```bash
cargo test --locked
STREAMARR_TEST_PYTHON="$(command -v python3)" bash tests/transfer.sh
```

The second command uses the cached Rust dependencies from the first.
It generates a test tone and a test pattern. The Rust test binary replaces
HTTP responses with local fixtures and runs the real extractor, transfer
worker and SQLite queue. The production binary contains no fixture mode.
In the server test environment, run `tests/api/test_youtube_downloads.py`
for the signed API boundary, selection, authorization, duplicate requests
and import checks. These tests establish behavior for the supplied
fixtures. They cannot establish a live provider's hit rate.

Review [yt-dlp's dependencies and license](https://github.com/yt-dlp/yt-dlp/tree/2026.12.12)
before updating the pinned wheels. Keep a working signed image digest
available for rollback and run both transfer tests and catalog tests
before promotion.
