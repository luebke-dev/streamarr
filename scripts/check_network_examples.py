"""Flag private infrastructure in tracked text, including comments and examples."""

import re
import sys
from pathlib import Path

# Existing generic fixtures, network ACLs and the Quadlet bridge.
EXAMPLES = {
    "10.0.0.0",
    "10.0.0.1",
    "10.0.0.5",
    "10.89.0.0",
    "10.89.0.1",
    "172.16.0.0",
    "172.20.0.2",
    "172.21.0.1",
    "172.21.0.3",
    "192.168.0.0",
    "192.168.1.1",
    "192.168.1.5",
    "192.168.1.10",
    "192.168.1.20",
    "host.docker.internal",
    "streamarr.internal",
    "home.internal",
    "other.internal",
}
PRIVATE = re.compile(
    rb"(?<![\w.])(?:(?:192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))"
    rb"(?:\.\d{1,3}){2}|10(?:\.\d{1,3}){3}|(?:[\w-]+\.)+(?:internal|lan|home\.arpa))\b",
    re.I,
)


def main(files):
    failed = False
    for name in files:
        path = Path(name)
        if path.is_symlink() or not path.is_file():
            continue
        data = path.read_bytes()
        if b"\x00" in data:
            continue
        for match in PRIVATE.finditer(data):
            if match.group().lower().decode("ascii") in EXAMPLES:
                continue
            line = data.count(b"\n", 0, match.start()) + 1
            print(
                f"{name}:{line}: use a documentation IP, example.test or configuration"
            )
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
