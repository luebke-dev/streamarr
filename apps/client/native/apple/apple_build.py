"""Build inputs shared by the Capacitor and SwiftUI projects."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLIENT = HERE.parents[1]
CAP = CLIENT / "src-capacitor"
ICONS = CLIENT / "public" / "icons"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def settings():
    version = read(CLIENT / "package.json")["version"].split("-")[0]
    build = os.getenv("APPLE_BUILD_NUMBER", "1")
    if not re.fullmatch(r"[1-9]\d*", build) or not re.fullmatch(
        r"\d+\.\d+\.\d+", version
    ):
        raise SystemExit("Expected numeric build number and calendar version.")
    return {
        "PRODUCT_BUNDLE_IDENTIFIER": read(CAP / "capacitor.config.json")["appId"],
        "MARKETING_VERSION": version,
        "CURRENT_PROJECT_VERSION": build,
    }


def render_icon(output, size, *, opaque=False, source=ICONS / "streamarr.svg"):
    magick = shutil.which("magick")
    if not magick:
        raise SystemExit("ImageMagick 7 is needed to package Streamarr's SVG.")
    command = [magick, "-background", "none", str(source), "-resize", f"{size}x{size}"]
    if opaque:
        command += ["-background", "#081329", "-alpha", "remove", "-alpha", "off"]
    subprocess.run(
        [*command, ("PNG24:" if opaque else "PNG32:") + str(output)], check=True
    )
