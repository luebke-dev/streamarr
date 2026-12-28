"""Use the pinned yt-dlp extractor for one selected video or one song search. No network here.

The parent owns all sockets, policy and destinations. Even child processes
inherit the network restriction. Raw extractor errors and signed URLs must
never reach logs, clients or SQLite.
"""

import base64
import contextlib
import ctypes
import errno
import io
import json
import re
import sys
from pathlib import Path


def offline():
    sec = ctypes.CDLL("libseccomp.so.2")
    sec.seccomp_init.argtypes = [ctypes.c_uint32]
    sec.seccomp_init.restype = ctypes.c_void_p
    sec.seccomp_rule_add.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    sec.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    sec.seccomp_load.argtypes = [ctypes.c_void_p]
    sec.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = sec.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError
    try:
        # The server also runs read-only with no capabilities. Block sockets,
        # alternate network interfaces and inspecting other processes here.
        for name in (
            "socket",
            "connect",
            "sendto",
            "sendmsg",
            "io_uring_setup",
            "io_uring_enter",
            "io_uring_register",
            "ptrace",
            "process_vm_readv",
            "process_vm_writev",
            "pidfd_getfd",
            "open_by_handle_at",
        ):
            nr = sec.seccomp_syscall_resolve_name(name.encode())
            if nr < 0 or sec.seccomp_rule_add(ctx, 0x00050000 | errno.EPERM, nr, 0):
                raise RuntimeError
        if sec.seccomp_load(ctx):
            raise RuntimeError
    finally:
        sec.seccomp_release(ctx)


def send(**data):
    print(
        json.dumps(data, ensure_ascii=True, allow_nan=False),
        file=sys.__stdout__,
        flush=True,
    )


def extract(video_id=None, *, query=None):
    import nodejs_wheel
    import yt_dlp
    from yt_dlp.extractor.youtube import YoutubeIE
    from yt_dlp.networking import Request, Response
    from yt_dlp.networking.exceptions import HTTPError

    class Extractor(yt_dlp.YoutubeDL):
        def urlopen(self, req):
            req = Request(req) if isinstance(req, str) else req
            if not isinstance(req, Request):
                raise ValueError
            # The broker has its own allowlist. No user cookies or credentials.
            headers = {
                k.lower(): v
                for k, v in req.headers.items()
                if k.lower()
                in (
                    "user-agent",
                    "accept",
                    "accept-language",
                    "content-type",
                    "x-youtube-client-name",
                    "x-youtube-client-version",
                    "x-goog-visitor-id",
                    "origin",
                )
            }
            send(
                request={
                    "url": req.url,
                    "method": req.method,
                    "headers": headers,
                    "body": base64.b64encode(req.data or b"").decode("ascii"),
                }
            )
            reply = json.loads(sys.stdin.buffer.readline(24 * 1024**2))
            response = Response(
                io.BytesIO(base64.b64decode(reply["body"], validate=True)),
                req.url,
                reply["headers"],
                reply["status"],
            )
            if not 200 <= response.status < 300:
                raise HTTPError(response)
            return response

    node = Path(nodejs_wheel.__file__).parent / "bin/node"
    config = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "cachedir": False,
        "skip_download": True,
        "check_formats": False,
        # We only accept complete HTTPS files. Optional manifests would ask
        # the broker for unrelated endpoints before returning direct formats.
        "extractor_args": {"youtube": {"skip": ["hls", "dash", "translated_subs"]}},
        "allow_unplayable_formats": False,
        "js_runtimes": {"node": {"path": str(node)}},
        "remote_components": set(),
        "extractor_retries": 0,
        "socket_timeout": 10,
        "fixup": "never",
        "ignore_no_formats_error": False,
        "proxy": "",
        "ffmpeg_location": "/nonexistent",
        "plugin_dirs": [],
    }
    with Extractor(config, auto_init=False) as service:
        if query is not None:
            return search_music(service, query)
        service.add_info_extractor(YoutubeIE())
        return service.extract_info(
            "https://www.youtube.com/watch?v=" + video_id,
            ie_key=YoutubeIE.ie_key(),
            download=False,
            process=True,
        )


def _runs(col, kind):
    body = col.get("musicResponsiveListItem" + kind + "ColumnRenderer") or {}
    return (body.get("text") or {}).get("runs") or []


def music_hit(renderer):
    """The flat extractor drops artist, album and duration. Read them
    before flattening and reject rows without sufficient identifying data.
    """
    from yt_dlp.utils import parse_duration

    video_id = (renderer.get("playlistItemData") or {}).get("videoId")
    if not isinstance(video_id, str) or not re.fullmatch(
        r"[a-zA-Z0-9_-]{11}", video_id
    ):
        return None
    cols = renderer.get("flexColumns") or []
    if len(cols) < 2:
        return None
    title = "".join(r.get("text", "") for r in _runs(cols[0], "Flex")).strip()
    artists, album, duration = [], "", None
    extras = [run for col in cols[1:] for run in _runs(col, "Flex")]
    extras += [
        run for col in renderer.get("fixedColumns") or [] for run in _runs(col, "Fixed")
    ]
    for run in extras:
        label = run.get("text", "").strip()
        endpoint = (run.get("navigationEndpoint") or {}).get("browseEndpoint") or {}
        page = (
            (endpoint.get("browseEndpointContextSupportedConfigs") or {}).get(
                "browseEndpointContextMusicConfig"
            )
            or {}
        ).get("pageType")
        if page in {"MUSIC_PAGE_TYPE_ARTIST", "MUSIC_PAGE_TYPE_USER_CHANNEL"}:
            artists.append(label)
        elif page == "MUSIC_PAGE_TYPE_ALBUM":
            album = label
        elif re.fullmatch(r"\d{1,2}:\d{2}", label):
            duration = parse_duration(label)
    credit = ", ".join(artists)
    if not (title and credit and duration and 1 <= duration <= 1200):
        return None
    if max(map(len, (title, credit, album))) > 256:
        return None
    return {
        "source_id": video_id,
        "title": title,
        "artist": credit,
        "album": album,
        "duration_ms": round(duration * 1000),
    }


def search_music(service, query):
    from itertools import islice
    from urllib.parse import quote_plus

    from yt_dlp.extractor.youtube import YoutubeMusicSearchURLIE

    class MusicSearch(YoutubeMusicSearchURLIE):
        def _music_reponsive_list_entry(self, renderer):
            try:
                hit = music_hit(renderer)
            except (TypeError, ValueError, AttributeError):
                return None
            if hit:
                row = super()._music_reponsive_list_entry(renderer)
                if row:
                    row["candidate"] = hit
                return row
            return None

    if not isinstance(query, str) or not 1 <= len(query) <= 250:
        raise ValueError
    service.add_info_extractor(MusicSearch())
    result = service.extract_info(
        "https://music.youtube.com/search?q=" + quote_plus(query) + "#songs",
        ie_key=MusicSearch.ie_key(),
        download=False,
        process=False,
    )
    return [
        entry["candidate"]
        for entry in islice(result["entries"], 12)
        if entry and "candidate" in entry
    ]


def text(info, name, size=256):
    value = info.get(name) or ""
    if not isinstance(value, str) or len(value) > size:
        raise ValueError
    return " ".join(value.split())


def select(info, source, kind):
    if (
        info.get("id") != source
        or info.get("_type", "video") != "video"
        or info.get("is_live")
        or info.get("is_upcoming")
        or info.get("has_drm")
        or info.get("live_status") not in (None, "not_live", "was_live")
        or info.get("availability") not in ("public", "unlisted")
        or (info.get("age_limit") or 0) > 0
    ):
        raise ValueError
    duration = info["duration"]
    if not isinstance(duration, (int, float)) or not 1 <= duration <= (
        1200 if kind == "audio" else 600
    ):
        raise ValueError
    metadata = {
        "source_id": source,
        "kind": kind,
        "title": text(info, "title"),
        "track": text(info, "track"),
        "artist": text(info, "artist"),
        "album": text(info, "album"),
        "channel": text(info, "channel"),
        "channel_id": text(info, "channel_id", 64),
        "duration_ms": round(duration * 1000),
    }
    if not metadata["title"] or not metadata["channel_id"]:
        raise ValueError

    # Select an original, directly downloadable track or a complete H.264
    # trailer. Never return manifests, fragments, auth cookies or live feeds.
    formats = [
        f
        for f in info["formats"]
        if not (f.get("has_drm") or f.get("fragments") or f.get("manifest_url"))
        and f.get("protocol") == "https"
        and f.get("url")
        and (f.get("acodec") or "").startswith("mp4a")
    ]
    if kind == "audio":
        formats = [
            f for f in formats if f.get("ext") == "m4a" and f.get("vcodec") == "none"
        ]
    elif kind == "trailer":
        formats = [
            f
            for f in formats
            if f.get("ext") == "mp4"
            and (f.get("vcodec") or "").startswith("avc1")
            and 0 < (f.get("height") or 0) <= 1080
        ]
    else:
        raise ValueError
    best = max(formats, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
    metadata["audio_kbps"] = max(
        0, round(best.get("abr") or (best.get("tbr") if kind == "audio" else None) or 0)
    )
    return {
        "metadata": metadata,
        "url": best["url"],
        "bytes": best.get("filesize"),
        "agent": (best.get("http_headers") or {}).get("User-Agent", ""),
    }


def main():
    offline()
    line = sys.stdin.buffer.readline(4096)
    if not line.endswith(b"\n"):
        raise ValueError
    request = json.loads(line)
    if not isinstance(request, dict) or len(request) != 1:
        raise ValueError
    match request:
        case {"search": str(query)} if 0 < len(query) <= 250:
            with contextlib.redirect_stdout(sys.stderr):
                hits = extract(query=query)
            send(hits=hits)
        case {"video": {"source_id": str(source), "kind": kind} as video} if (
            len(video) == 2
            and kind in ("audio", "trailer")
            and re.fullmatch(r"[a-zA-Z0-9_-]{11}", source)
        ):
            with contextlib.redirect_stdout(sys.stderr):
                result = select(extract(source), source, kind)
            send(result=result)
        case _:
            raise ValueError


if __name__ == "__main__":
    try:
        main()
    except Exception:
        send(error="unavailable_source")
        sys.exit(1)
