"""Exercise the actual pinned extractor in an offline container.

Run with python -I -B tests/test_extractor.py. The page, channel, metadata
and formats are synthetic. No network, private content or account required.
"""

import base64
import importlib.util
import json
import subprocess
import sys
import unittest
import urllib.parse
from pathlib import Path

source = "USERFIX1234"
script = Path(__file__).resolve().parents[1] / "extract.py"
fmt = dict(
    itag=18,
    mimeType='video/mp4; codecs="avc1.42001E, mp4a.40.2"',
    bitrate=320000,
    width=640,
    height=360,
    quality="medium",
    qualityLabel="360p",
    fps=24,
    contentLength="654321",
    url="https://fixture.googlevideo.com/videoplayback",
)
audio = dict(
    itag=140,
    mimeType='audio/mp4; codecs="mp4a.40.2"',
    bitrate=126000,
    audioQuality="AUDIO_QUALITY_MEDIUM",
    quality="tiny",
    contentLength="424242",
    url="https://fixture.googlevideo.com/videoplayback",
)
channel = "UC" + "t" * 22
response = dict(
    playabilityStatus={"status": "OK"},
    videoDetails=dict(
        videoId=source,
        author="Streamarr fixture",
        viewCount="10",
        channelId=channel,
        title="Lab - Calibration",
        lengthSeconds="12",
        shortDescription="test",
        isLiveContent=False,
        isPrivate=False,
        isCrawlable=True,
    ),
    streamingData=dict(
        expiresInSeconds="3600",
        formats=[fmt],
        adaptiveFormats=[audio],
        # These optional URLs must never be requested, even when present.
        hlsManifestUrl="https://manifest.googlevideo.com/mock/stream.m3u8",
        dashManifestUrl="https://manifest.googlevideo.com/mock/stream.mpd",
    ),
    microformat=dict(
        playerMicroformatRenderer={
            "isFamilySafe": True,
            "isUnlisted": False,
            "availableCountries": ["US"],
            "category": "Music",
            "uploadDate": "2020-01-03",
        }
    ),
)
webpage = (
    '<html><head><title>Lab - Calibration</title></head><body><script>var ytInitialData = {"contents":{"twoColumnWatchNextResults":{"results":{"results":{"contents":[{"videoPrimaryInfoRenderer":{"title":{"simpleText":"Lab - Calibration"}}}]}}}}};</script><script>var ytInitialPlayerResponse='
    + json.dumps(response)
    + ";</script></body></html>"
).encode()


def music_column(*runs):
    return {"musicResponsiveListItemFlexColumnRenderer": {"text": {"runs": list(runs)}}}


def credit(label, kind):
    return {
        "text": label,
        "navigationEndpoint": {
            "browseEndpoint": {
                "browseEndpointContextSupportedConfigs": {
                    "browseEndpointContextMusicConfig": {
                        "pageType": "MUSIC_PAGE_TYPE_" + kind
                    }
                }
            }
        },
    }


def search_page():
    items = [
        {
            "musicResponsiveListItemRenderer": {
                "playlistItemData": {"videoId": source},
                "flexColumns": [
                    music_column({"text": "Calibration"}),
                    music_column(
                        credit("Lab", "ARTIST"),
                        {"text": " • "},
                        credit("Signals", "ALBUM"),
                        {"text": "0:12"},
                    ),
                ],
            }
        }
    ]
    render = {
        "sectionListRenderer": {
            "contents": [{"musicShelfRenderer": {"contents": items}}]
        }
    }
    return {
        "contents": {
            "tabbedSearchResultsRenderer": {
                "tabs": [{"tabRenderer": {"content": render}}]
            }
        }
    }


def fixture_extract(kind):
    request = (
        {"search": "Lab Calibration"}
        if kind == "search"
        else {"video": {"source_id": source, "kind": kind}}
    )
    with subprocess.Popen(
        [sys.executable, "-I", "-B", str(script)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "YTDLP_NO_PLUGINS": "1",
            "HOME": "/nonexistent",
        },
    ) as proc:
        proc.stdin.write(json.dumps(request).encode() + b"\n")
        proc.stdin.flush()
        result = {}
        for line in proc.stdout:
            data = json.loads(line)
            if "request" in data:
                req = data["request"]
                parsed = urllib.parse.urlsplit(req["url"])
                if parsed.hostname not in (
                    "www.youtube.com",
                    "music.youtube.com",
                    "youtubei.googleapis.com",
                ):
                    raise AssertionError(parsed.hostname)
                body = (
                    webpage
                    if parsed.path == "/watch"
                    else json.dumps(response).encode()
                    if parsed.path.endswith("/player")
                    else b"{}"
                )
                if kind == "search":
                    assert parsed.hostname == "music.youtube.com"
                    if parsed.path == "/youtubei/v1/search":
                        assert (
                            json.loads(base64.b64decode(req["body"]))["query"]
                            == "Lab Calibration"
                        )
                        body = json.dumps(search_page()).encode()
                    else:
                        assert parsed.path in {"", "/"}, repr(parsed.path)
                reply = dict(
                    status=200,
                    headers={
                        "content-type": "text/html"
                        if parsed.path == "/watch"
                        else "application/json"
                    },
                    body=base64.b64encode(body).decode(),
                )
                proc.stdin.write(json.dumps(reply).encode() + b"\n")
                proc.stdin.flush()
            else:
                result = data
        if proc.wait(timeout=10):
            raise AssertionError("Fixture rejected")
        return result["hits" if kind == "search" else "result"]


class TestContract(unittest.TestCase):
    def test_music_search(self):
        self.assertEqual(
            fixture_extract("search"),
            [
                {
                    "source_id": source,
                    "title": "Calibration",
                    "album": "Signals",
                    "artist": "Lab",
                    "duration_ms": 12000,
                }
            ],
        )

    def test_extractor_rejects_ambiguous_or_incomplete_input(self):
        for frame in (
            b'{"search":"Lab","video":{}}\n',
            b'{"video":{"kind":"unknown","source_id":"USERFIX1234"}}\n',
            b'{"search":"Lab"}',
        ):
            with self.subTest(frame=frame):
                result = subprocess.run(
                    [sys.executable, "-I", "-B", str(script)],
                    input=frame,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(result.returncode, 1)
                self.assertEqual(
                    json.loads(result.stdout), {"error": "unavailable_source"}
                )

    def test_extract(self):
        for kind, size in (("audio", 424242), ("trailer", 654321)):
            with self.subTest(kind=kind):
                result = fixture_extract(kind)
                self.assertEqual(result["metadata"]["source_id"], source)
                self.assertEqual(result["metadata"]["duration_ms"], 12000)
                self.assertEqual(result["metadata"]["kind"], kind)
                self.assertEqual(result["bytes"], size)
                self.assertEqual(result["url"], audio["url"])

    def test_refuse(self):
        spec = importlib.util.spec_from_file_location("extract", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sample = dict(
            url=audio["url"],
            protocol="https",
            ext="m4a",
            acodec="mp4a.40.2",
            vcodec="none",
        )
        info = dict(
            id=source,
            title="Fixture",
            channel_id=channel,
            duration=12,
            availability="public",
            formats=[sample],
        )
        self.assertEqual(mod.select(info, source, "audio")["url"], audio["url"])
        for key, value in (
            ("id", "OTHERTEST01"),
            ("availability", "private"),
            ("availability", "subscriber_only"),
            ("is_live", True),
            ("live_status", "is_upcoming"),
            ("has_drm", True),
            ("duration", 1250),
            ("age_limit", 18),
            ("title", ""),
            ("_type", "playlist"),
            ("formats", [dict(sample, has_drm=True)]),
            ("formats", [dict(sample, fragments=[1])]),
            ("formats", [dict(sample, manifest_url="https://invalid/")]),
        ):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    mod.select(info | {key: value}, source, "audio")

    def test_network_is_disabled(self):
        code = """import runpy,socket,sys
runpy.run_path(sys.argv[1])['offline']()
try:
    socket.socket()
except PermissionError:
    sys.exit(0)
sys.exit(1)"""
        subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(script)],
            check=True,
            timeout=10,
        )


if __name__ == "__main__":
    unittest.main()
