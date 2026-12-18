"""Run on the Linux Docker host: python3 probe-graphics.py ./data/cache"""

import argparse
import json
import os
import subprocess
import shutil
import tempfile
import time
from pathlib import Path


def run(*args, source=None):
    try:
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-xerror", *args],
            input=source,
            capture_output=True,
            timeout=12,
            check=True,
        )
        return result.stdout or True
    except (OSError, subprocess.SubprocessError):
        return None


def probe(index, vaapi=False):
    source = ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=1", "-frames:v", "2"]
    results = {}
    for codec, software in (
        ("h264", "libx264"),
        ("hevc", "libx265"),
        ("av1", "libaom-av1"),
        ("vp9", "libvpx-vp9"),
    ):
        fmt = "ivf" if codec in ("av1", "vp9") else codec
        if vaapi:
            encoded = run(
                "-vaapi_device",
                index,
                *source,
                "-vf",
                "format=nv12,hwupload",
                "-c:v",
                codec + "_vaapi",
                "-f",
                fmt,
                "pipe:1",
            )
        else:
            encoded = run(
                *source, "-c:v", codec + "_nvenc", "-gpu", index, "-f", fmt, "pipe:1"
            )
        sample = encoded or run(
            *source, "-threads", "2", "-c:v", software, "-f", fmt, "pipe:1"
        )
        decoded = None
        if isinstance(sample, bytes):
            decoder = (
                [
                    "-hwaccel",
                    "vaapi",
                    "-hwaccel_device",
                    index,
                    "-hwaccel_output_format",
                    "vaapi",
                ]
                if vaapi
                else ["-c:v", codec + "_cuvid", "-gpu", index]
            )
            output = ["-vf", "hwdownload,format=nv12"] if vaapi else []
            decoded = bool(
                run(
                    *decoder,
                    "-f",
                    fmt,
                    "-i",
                    "pipe:0",
                    *output,
                    "-frames:v",
                    "2",
                    "-f",
                    "null",
                    "-",
                    source=sample,
                )
            )
        results[codec] = {"encode": bool(encoded), "decode": decoded}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    target = parser.parse_args().directory
    rows = (
        subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=index,pci.bus_id,name,memory.total",
                "--format=csv,noheader,nounits",
            ],
            text=True,
        )
        if shutil.which("nvidia-smi")
        else ""
    )
    devices = {}
    for line in rows.splitlines():
        index, bus, model, memory = line.split(", ")
        codecs = probe(index)
        devices[bus.lower()[-12:]] = {
            "model": model,
            "memory": int(memory),
            "codecs": codecs,
        }
        print(model, codecs)  # noqa: T201
    for node in Path("/sys/class/drm").glob("renderD*"):
        gpu = (node / "device").resolve()
        vendor = (gpu / "vendor").read_text().strip()
        if vendor not in ("0x1002", "0x8086"):
            continue
        model = "AMD" if vendor == "0x1002" else "Intel"
        codecs = probe("/dev/dri/" + node.name, vaapi=True)
        devices[gpu.name] = {"model": model, "codecs": codecs}
        print(model, codecs)  # noqa: T201
    with tempfile.NamedTemporaryFile(mode="w", dir=target, delete=False) as report:
        json.dump({"tested": int(time.time()), "devices": devices}, report)
        os.fchmod(report.fileno(), 0o644)
    os.replace(report.name, target / "graphics-v1.json")


if __name__ == "__main__":
    main()
