# /// script
# requires-python = ">=3.11"
# dependencies = ["opencv-python-headless>=4.10,<5"]
# ///
"""Offline check of icon matching on cropped HUD images at a fixed UI scale.

uv run aura_probe.py reference.png --icon 20,5,32 later.png
Only use crops of the relevant aura row. No game input or frame capture.
"""
import argparse
import time

import cv2
import numpy as np


def read(path):
    frame = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if frame is None:
        raise ValueError(f"Cannot read {path}")
    return frame


def template(frame, box):
    x, y, side = box
    height, width = frame.shape
    if min(x, y) < 0 or side < 12 or x + side > width or y + side > height:
        raise ValueError("Invalid icon bounds")
    # Ignore border highlights and the stack counter near the lower edge.
    margin = max(1, side // 10)
    patch = frame[y + margin:y + side * 3 // 4, x + margin:x + side - margin]
    if patch.std() < 8:
        raise ValueError("Insufficient icon contrast")
    return patch.copy(), margin


def locate(frame, icon):
    patch, margin = icon
    if any(a < b for a, b in zip(frame.shape, patch.shape)):
        raise ValueError("Frame smaller than template")
    scores = cv2.matchTemplate(frame, patch, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    return score, (x - margin, y - margin)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference")
    parser.add_argument("--icon", action="append", required=True, help="left,top,side in pixels (repeatable)")
    parser.add_argument("--threshold", type=float, default=0.85, help="minimum correlation, 0 to 1")
    parser.add_argument("frames", nargs="+")
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1:
        parser.error("Expected a threshold between 0 and 1")
    reference = read(args.reference)
    try:
        icons = [template(reference, tuple(map(int, box.split(",")))) for box in args.icon]
    except ValueError as exc:
        parser.error(str(exc))
    for path in args.frames:
        frame = read(path)
        start = time.perf_counter()
        matches = [locate(frame, icon) for icon in icons]
        elapsed = (time.perf_counter() - start) * 1000
        print(f"{path} match_ms={elapsed:.2f}")
        for box, (score, position) in zip(args.icon, matches):
            state = "match" if score >= args.threshold else "unknown"
            print(f"  icon={box} {state} correlation={score:.3f} best={position}")


if __name__ == "__main__":
    main()
