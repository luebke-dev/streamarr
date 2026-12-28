"""Offline evaluation for #53, with generated audio and a video test pattern.

Run on Linux with the exact yt-dlp wheel as the only argument. Bubblewrap
gives the fixture and extractor their own loopback interface and tmpfs.
The script never accepts an input URL, credentials or a media directory.
"""

import hashlib
import json
import os
import ssl
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SHA256 = "76b13e5485f34841bf10807be1103bb9d8e0551c0aef9aedbfd0e8eb69d9d974"


def run(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, timeout=30).stdout


# fmt: off
def fixtures():
    Path("origin").mkdir()
    Path("output").mkdir()

    def encode(*args):
        run("ffmpeg", "-v", "error", "-nostdin", "-threads", "2", *args)

    encode(
        "-f", "lavfi", "-i", "sine=997:sample_rate=48000:duration=12",
        "-metadata", "artist=Lab", "-metadata", "title=Calibration",
        "-metadata", "album=Instrument test", "-metadata", "track=3",
        "-c:a", "flac", "origin/signal.flac",
    )
    for codec, suffix in (("aac", "m4a"), ("libopus", "opus")):
        encode(
            "-i", "origin/signal.flac", "-map_metadata", "-1", "-c:a", codec, "origin/signal." + suffix
        )
    encode(
        "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=12", "-i", "origin/signal.m4a",
        "-metadata:s:a:0", "language=deu", "-c:a", "copy", "-c:v", "libx264",
        "-threads:v", "2", "-preset", "veryfast", "-g", "48", "-sc_threshold", "0", "origin/clip.mp4",
    )
    for kind, filename, args in (
        ("hls", "clip.m3u8", ["-hls_time", "2", "-hls_playlist_type", "vod"]),
        ("dash", "clip.mpd", ["-seg_duration", "2"]),
    ):
        encode(
            "-i", "origin/clip.mp4", "-map", "0", "-c", "copy", "-f", kind,
            *args, "origin/" + filename,
        )
    for element, source in (("audio", "signal.m4a"), ("video", "clip.mp4")):
        Path("origin", element + ".html").write_text(
            '<!DOCTYPE html><html><head><title>Generated fixture</title></head><body>'
            f'<{element} controls><source src="{source}" type="{element}/mp4"></{element}>'
            '</body></html>'
        )
    Path("origin/unavailable.html").write_text("<html><title>No media</title></html>")


# fmt: on
class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args):
        super().__init__(*args, directory="origin")

    def send_error(self, code, message=None, explain=None):
        if code == 404 and self.path == "/clip2.ts":
            self.server.missing_fragment.set()
        super().send_error(code, message, explain)

    def log_message(self, *args):
        pass


# fmt: off
def origin():
    run(
        "openssl", "req", "-config", "/dev/null", "-newkey", "ec",
        "-pkeyopt", "ec_paramgen_curve:prime256v1", "-x509", "-noenc",
        "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
        "-keyout", "key.pem", "-out", "cert.pem",
    )
    # fmt: on
    os.environ["SSL_CERT_FILE"] = "/tmp/cert.pem"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain("cert.pem", "key.pem")
    service = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    service.missing_fragment = threading.Event()
    service.socket = context.wrap_socket(service.socket, server_side=True)
    threading.Thread(target=service.serve_forever, daemon=True).start()
    return service


def trial(server, name, reference, *, reject=False):
    key = "incomplete" if reject and name.endswith(".m3u8") else name
    template = "output/" + key + ".%(ext)s"
    # fmt: off
    args = [
        sys.executable, "-S", "-m", "yt_dlp",
        "--ignore-config", "--no-plugin-dirs", "--no-js-runtimes", "--no-remote-components",
        "--no-playlist", "--no-update", "--no-cache-dir", "--proxy", "",
        "--socket-timeout", "3", "--retries", "0", "--fragment-retries", "0",
        "--abort-on-unavailable-fragments", "--downloader", "native", "--abort-on-error",
        "--quiet", "--max-filesize", "8M", "--use-extractors", "html5,generic",
        "--print", "after_move:filepath", "-o", template, f"https://127.0.0.1:{server.server_port}/{name}",
    ]
    # fmt: on
    start = time.monotonic()
    with (
        Path("result").open("w") as out,
        Path("diagnostic").open("w") as err,
        subprocess.Popen(args, stdout=out, stderr=err) as proc,
    ):
        _, status, usage = os.wait4(proc.pid, 0)
        proc.returncode = os.waitstatus_to_exitcode(status)
    result = {
        "source": key,
        "seconds": round(time.monotonic() - start, 3),
        "peak_mib": round(usage.ru_maxrss / 1024, 2),
    }
    if reject:
        if not proc.returncode:
            raise RuntimeError(name + " accepted invalid input")
        if key == "incomplete" and not server.missing_fragment.is_set():
            raise RuntimeError("Expected a request for the missing HLS fragment")
        if key != "incomplete" and "Unsupported URL" not in Path("diagnostic").read_text():
            raise RuntimeError("Unexpected error for unsupported page")
        return {**result, "rejected": True}
    if proc.returncode:
        raise RuntimeError(name + " failed: " + Path("diagnostic").read_text()[-400:])
    file = Path(Path("result").read_text().strip()).resolve(strict=True)
    if file.parent != Path("output").resolve() or file.stat().st_size > 8 * 1024**2:
        raise RuntimeError("Unexpected output")
    if reference and file.read_bytes() != Path("origin", reference).read_bytes():
        raise RuntimeError("Direct file changed")
    return verify(path=file, name=name, result=result)


# fmt: off
def inspect(path):
    return json.loads(
        run(
            "ffprobe", "-v", "error", "-count_frames", "-show_streams",
            "-show_format", "-of", "json", str(path),
        )
    )


def verify(path, name, result):
    probe = inspect(path)
    video = [s for s in probe["streams"] if s["codec_type"] == "video"]
    audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    if (name.startswith("clip.") or name == "video.html") and (
        len(video) != 1 or int(video[0]["nb_read_frames"]) != 288
    ):
        raise RuntimeError("Partial clip")
    if abs(float(probe["format"]["duration"]) - 12) > 0.15:
        raise RuntimeError("Unexpected duration")
    run(
        "ffmpeg", "-v", "error", "-nostdin", "-xerror", "-protocol_whitelist", "file",
        "-i", str(path), "-map", "0:a:0", "-f", "null", "-",
    )
    if name == "clip.mpd":
        restored = Path("output/restored.mp4")
        run(
            "ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0",
            "-c", "copy", "-metadata:s:a:0", "language=deu", str(restored),
        )
        streams = inspect(restored)["streams"]
        if not any(s.get("tags", {}).get("language") == "deu" and s["codec_type"] == "audio" for s in streams):
            raise RuntimeError("Audio language could not be restored")
        result["restored"] = True
    # fmt: on
    return {
        **result,
        "codec": audio["codec_name"],
        "language": audio.get("tags", {}).get("language"),
        "frames": int(video[0]["nb_read_frames"]) if video else None,
        "tagged": bool(probe["format"].get("tags", {}).get("artist")),
    }


def check(wheel):
    if (
        not wheel.is_file()
        or wheel.stat().st_size > 10000000
        or hashlib.sha256(wheel.read_bytes()).hexdigest() != SHA256
    ):
        raise SystemExit("Expected the pinned yt-dlp 2026.12.12 wheel.")


# fmt: off
def sandbox(wheel):
    check(wheel)
    subprocess.run(
        [
            "bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
            "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp/home",
            "--setenv", "LANG", "C.UTF-8", "--setenv", "PYTHONPATH", "/tool.whl",
            "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/tmp/home",
            "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache",
            "--ro-bind", str(wheel), "/tool.whl",
            "--ro-bind", str(Path(__file__).resolve()), "/fixture.py",
            "--chdir", "/tmp", "--", "/usr/bin/python3", "-I", "-S", "/fixture.py",
        ],
        check=True,
        timeout=180,
    )


# fmt: on
def main():
    if len(sys.argv) == 2:
        sandbox(Path(sys.argv[1]).resolve())
    elif __file__ == "/fixture.py" and Path.cwd() == Path("/tmp"):
        check(Path("/tool.whl"))
        fixtures()
        with origin() as server:
            for name in (
                "signal.flac",
                "signal.m4a",
                "signal.opus",
                "audio.html",
                "clip.mp4",
                "video.html",
                "clip.m3u8",
                "clip.mpd",
            ):
                reference = {
                    "audio.html": "signal.m4a",
                    "video.html": "clip.mp4",
                    "clip.m3u8": None,
                    "clip.mpd": None,
                }.get(name, name)
                print(json.dumps(trial(server, name, reference)), flush=True)
            Path("origin/clip2.ts").unlink()
            for name in ("clip.m3u8", "unavailable.html"):
                print(json.dumps(trial(server, name, None, reject=True)), flush=True)
            server.shutdown()
    else:
        raise SystemExit(
            "Usage: python tools/quality/yt_dlp_fixtures.py yt_dlp-2026.12.12-py3-none-any.whl"
        )


if __name__ == "__main__":
    main()
