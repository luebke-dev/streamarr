"""Headless fixture display inside an offline, disposable runner. No host socket."""

import ctypes as c
import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path


def find(node):
    if node.get("name") == "Streamarr fixture":
        return {**node["rect"], "id": node["window"]}
    for entry in node.get("nodes", []) + node.get("floating_nodes", []):
        if rect := find(entry):
            return rect
    return None


class _XImage(c.Structure):
    """Prefix of XImage for the headless x86_64 XWayland test server."""

    _fields_ = [
        ("width", c.c_int),
        ("height", c.c_int),
        ("xoffset", c.c_int),
        ("format", c.c_int),
        ("data", c.c_void_p),
        ("byte_order", c.c_int),
        ("unit", c.c_int),
        ("bit_order", c.c_int),
        ("padding", c.c_int),
        ("depth", c.c_int),
        ("stride", c.c_int),
        ("bits", c.c_int),
    ]


def reviewed_click(x11, display, rect):
    """Only for this test dialog. The production agent sees its pixels, not its coordinates."""
    w, h = rect["width"], rect["height"]
    assert 400 <= w <= 1280 and 180 <= h <= 720
    x11.XGetImage.restype = c.POINTER(_XImage)
    source = x11.XGetImage(display, c.c_ulong(rect["id"]), 0, 0, w, h, c.c_ulong(-1), 2)
    try:
        im = source.contents
        assert (im.width, im.height, im.bits, im.stride, im.byte_order) == (
            w,
            h,
            32,
            w * 4,
            0,
        )
        data = c.string_at(im.data, im.stride * h)
    finally:
        x11.XDestroyImage(source)
    raw = Path("/streamarr/reports/window.tmp")
    raw.write_bytes(struct.pack("<4I", rect["x"], rect["y"], w, h) + data)
    raw.chmod(0o644)
    raw.rename(raw.with_suffix(".bin"))
    signal = Path("/streamarr/control/fixture.json")
    for _ in range(400):
        if signal.exists():
            x, y = json.loads(signal.read_text())
            # Even a malformed test response must not click outside the fixture.
            assert 110 < x - rect["x"] < 410 and 110 < y - rect["y"] < 180
            return x, y
        time.sleep(0.1)
    raise TimeoutError("Test adapter did not approve the expected click")


def drive(rect, setup):
    # This display is entirely synthetic. Verify a known rendered control, then
    # issue exactly one event to it. Never read or click a real user's screen.
    x11 = c.CDLL("libX11.so.6")
    test = c.CDLL("libXtst.so.6")
    x11.XOpenDisplay.restype = c.c_void_p
    display = c.c_void_p(x11.XOpenDisplay(None))
    assert display
    if setup:
        x, y = rect["x"] + 145, rect["y"] + 151
        window = c.c_ulong(rect["id"])
        x11.XGetImage.restype = c.c_void_p
        image = c.c_void_p(
            x11.XGetImage(display, window, 145, 151, 1, 1, c.c_ulong(-1), 2)
        )
        assert image
        pixel = x11.XGetPixel(image, 0, 0) & 0xFFFFFF
        assert pixel == 0x1FBF5E, (rect, hex(pixel))
        if os.getenv("STREAMARR_FIXTURE_ASSISTANT") == "1":
            x, y = reviewed_click(x11, display, rect)
        test.XTestFakeMotionEvent(display, 0, x, y, 0)
        x11.XSync(display, 0)
        time.sleep(0.5)
        for down in (1, 0):
            test.XTestFakeButtonEvent(display, 1, down, 100)
    else:
        key = x11.XKeysymToKeycode(display, 0xFF0D)
        for down in (1, 0):
            test.XTestFakeKeyEvent(display, key, down, 100)
    x11.XSync(display, 0)
    x11.XCloseDisplay(display)
    sys.stdout.write("Fixture window confirmed\n")
    sys.stdout.flush()


def run():
    setup = os.environ["STREAMARR_BUILD_PHASE"] == "setup"
    command = [
        "/usr/bin/python3",
        "-I",
        "-B",
        "-S",
        "/test/agent.pyz",
        "session",
        "linux" if os.environ.get("STREAMARR_GE_PROTON") == "1" else "wine",
    ]
    with subprocess.Popen(command) as process:
        try:
            for _ in range(120):
                if process.poll() is not None:
                    raise RuntimeError(
                        f"Runner closed before display ({process.returncode})"
                    )
                tree = subprocess.check_output(["swaymsg", "-rt", "get_tree"])
                if rect := find(json.loads(tree)):
                    time.sleep(0.5)
                    if not setup:
                        for _ in range(80):
                            if Path("/tmp/streamarr-test-ready").is_file():
                                break
                            time.sleep(0.1)
                        else:
                            raise TimeoutError("Missing game process after setup")
                    drive(rect, setup)
                    break
                time.sleep(0.5)
            else:
                raise TimeoutError("Missing test window")
            if setup:
                status = Path("/streamarr/reports/status.json")
                for _ in range(80):
                    if (
                        status.exists()
                        and json.loads(status.read_text())["state"] == "finished"
                    ):
                        return 0
                    if process.poll() is not None:
                        return process.returncode
                    time.sleep(0.5)
                raise TimeoutError("Fixture completion timed out")
            result = process.wait(40)
            assert not Path("/tmp/streamarr-test-ready").exists()
            assert (
                Path("/home/retro/streamarr-saves/Save/local.dat").read_bytes() == b"S"
            )
            assert len(list(Path("/home/retro/streamarr-mods").rglob("skin"))) == 1
            return result
        finally:
            if process.poll() is None:
                process.kill()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        try:
            Path("/tmp/fixture-result").write_text(str(run()))
        finally:
            subprocess.run(["swaymsg", "exit"], check=False)
    else:
        os.environ.update(
            HOME="/home/retro",
            XDG_RUNTIME_DIR="/tmp/fixture-runtime",
            WLR_BACKENDS="headless",
            WLR_HEADLESS_OUTPUTS="1",
            WLR_RENDERER="pixman",
            WLR_LIBINPUT_NO_DEVICES="1",
            STREAMARR_SKIP_DXVK="1",
            WINEDEBUG="-all",
        )
        os.umask(0o077)
        Path(os.environ["XDG_RUNTIME_DIR"]).mkdir(mode=0o700)
        conf = Path("/tmp/fixture-config")
        conf.write_text(
            "output * mode 1280x720\ndefault_border none\ndefault_floating_border none\n"
            "xwayland enable\nexec python3 -I -B /test/display.py drive\n"
        )
        subprocess.run(
            ["dbus-run-session", "--", "sway", "--unsupported-gpu", "-c", str(conf)],
            timeout=125,
            check=True,
        )
        sys.exit(int(Path("/tmp/fixture-result").read_text()))
