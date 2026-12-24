"""Flag long exact copies across maintained production sources."""

import hashlib
import subprocess
import sys
from pathlib import Path

ROOTS = (
    "apps/server/src",
    "apps/client/src",
    "apps/client/src-tauri/src",
    "apps/client/src-tauri/player/src",
    "apps/client/native/android",
    "apps/client/android-resources",
    "services/coordinator/src",
    "services/downloaders",
)
SUFFIXES = {".py", ".vue", ".js", ".ts", ".kt", ".java", ".rs"}
WINDOW = 24


def duplicates(paths):
    seen = {}
    reported = set()
    for path in paths:
        if (
            not path.is_file()
            or path.suffix not in SUFFIXES
            or {
                "vendor",
                "generated",
                "i18n",
                "tests",
                "test",
            }.intersection(path.parts)
        ):
            continue
        lines = [
            (number, line)
            for number, raw in enumerate(path.read_text().splitlines(), 1)
            if len(line := raw.strip()) > 3
            and not line.startswith(("#", "//", "*", "<!--"))
        ]
        for start in range(len(lines) - WINDOW + 1):
            block = "\n".join(line for _, line in lines[start : start + WINDOW])
            digest = hashlib.blake2b(block.encode(), digest_size=16).digest()
            number = lines[start][0]
            other, pos = seen.setdefault(digest, (path, number))
            if path != other and (path, other) not in reported:
                reported.add((path, other))
                yield f"{path}:{number} repeats {WINDOW}+ lines from {other}:{pos}"


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    files = subprocess.check_output(
        [
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            *ROOTS,
        ],
        cwd=root,
    ).decode()
    issues = list(duplicates(root / name for name in files.split("\0") if name))
    for issue in issues:
        print(issue)
    sys.exit(bool(issues))
