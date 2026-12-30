#!/usr/bin/env python3
"""Manage Streamarr's CalVer across the product manifests and lockfiles.

Usage:
    tools/release/version.py show          # print the product version
    tools/release/version.py check         # exit 1 if any manifest disagrees
    tools/release/version.py notes         # render this version's GitHub release notes
    tools/release/version.py next beta|rc|stable|patch  # prepare a release locally
    tools/release/version.py set 2026.12.0-beta.1  # write the version everywhere
"""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION_FILE = ROOT / "VERSION"

# Bound the counters so every supported version has an ordered Android code.
RC_OFFSET = 100
FINAL = 200
CALVER = re.compile(
    r"(?P<year>20[0-9]{2})\.(?P<month>[1-9]|1[0-2])\.(?P<patch>0|[1-9][0-9]?)"
    r"(?:-(?P<stage>beta|rc)\.(?P<number>[1-9][0-9]?))?"
)


def parse(value: str) -> tuple[int, int, int, int]:
    match = CALVER.fullmatch(value)
    if not match:
        raise ValueError(
            f"Invalid CalVer {value!r}. Expected YYYY.M.PATCH[-beta.N|-rc.N]"
        )
    sequence = FINAL
    if match["stage"]:
        sequence = int(match["number"])
        if match["stage"] == "rc":
            sequence += RC_OFFSET
    return int(match["year"]), int(match["month"]), int(match["patch"]), sequence


def next_version(current: str, kind: str, today: date) -> str:
    year, month, patch, sequence = parse(current)
    if kind == "beta":
        if (today.year, today.month) > (year, month):
            return f"{today.year}.{today.month}.0-beta.1"
        if sequence < 99:
            return f"{year}.{month}.{patch}-beta.{sequence + 1}"
    if kind == "rc" and sequence < FINAL - 1:
        number = max(sequence - RC_OFFSET, 0) + 1
        return f"{year}.{month}.{patch}-rc.{number}"
    if kind == "stable" and sequence < FINAL:
        return current.split("-")[0]
    if kind == "patch" and sequence == FINAL and patch < 99:
        return f"{year}.{month}.{patch + 1}"
    raise ValueError(f"Cannot prepare {kind} from {current}")


def channels(version: str, published: list[str]) -> list[str]:
    """Resolve moving tags from published releases, including older-line fixes."""
    current = parse(version)
    year, month, patch, sequence = current
    previous = {
        parse(tag[1:])
        for tag in published
        if tag.startswith("v") and CALVER.fullmatch(tag[1:])
    }
    stable = {v for v in previous if v[3] == FINAL}
    if sequence == FINAL:
        if patch == 0 and not any(
            v[:3] == current[:3] and v[3] < RC_OFFSET for v in previous
        ):
            raise ValueError("Publish a beta before the monthly release")
        if patch and (year, month, patch - 1, FINAL) not in stable:
            raise ValueError("Previous patch has not been published")
    elif any(v[:3] == current[:3] for v in stable):
        raise ValueError("This version has already reached stable")

    tags = [version]
    if sequence == FINAL:
        if not any(v[:2] == current[:2] and v > current for v in stable):
            tags.append(f"{year}.{month}")
        if not any(v > current for v in stable):
            tags.extend(["stable", "latest"])
    if not any(v > current for v in previous):
        tags.append("beta")
    return tags


CHART = ROOT / "deployment/helm/streamarr/Chart.yaml"
LOCKS = [ROOT / "apps/server/uv.lock", ROOT / "apps/client/src-tauri/Cargo.lock"]
LOCK_PATTERN = re.compile(r'(?m)^name = "streamarr"\nversion = "([^"]+)"')


def lock_version(path: Path, version: str) -> str:
    # uv records prereleases using normalized PEP 440 spelling.
    if path.name == "uv.lock":
        return version.replace("-beta.", "b").replace("-rc.", "rc")
    return version


JSON_TARGETS = [
    ROOT / "apps/client" / "package.json",
    ROOT / "apps/client" / "src-capacitor" / "package.json",
    ROOT / "apps/client" / "src-tauri" / "tauri.conf.json",
]
TOML_TARGETS = [
    ROOT / "apps/server" / "pyproject.toml",
    ROOT / "apps/client" / "src-tauri" / "Cargo.toml",
]

# Crates and services that are internal: they are not shipped to anyone, so they
# carry their own version and are deliberately not touched here.
INTERNAL = [
    ROOT / "apps/client" / "src-tauri" / "player" / "Cargo.toml",
    ROOT / "services/coordinator" / "Cargo.toml",
    ROOT / "services/downloaders" / "torrent" / "Cargo.toml",
    ROOT / "services/downloaders" / "usenet" / "Cargo.toml",
    ROOT / "services/downloaders" / "ytdlp" / "Cargo.toml",
]


def read_version() -> str:
    if not VERSION_FILE.exists():
        sys.exit("VERSION is missing - it is the source of truth")
    return VERSION_FILE.read_text(encoding="utf-8").strip()


def _read_json_version(path: Path) -> str | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get("version")


def _package_section(text: str) -> str | None:
    match = re.search(
        r"^\[package\]\s*$(.*?)(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL
    )
    return match.group(1) if match else None


def _read_toml_version(path: Path) -> str | None:
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    section = re.search(
        r"^\[project\]\s*$(.*?)(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL
    )
    if section:
        match = re.search(r'^version\s*=\s*"([^"]+)"', section.group(1), re.MULTILINE)
        if match:
            return match.group(1)
    package = _package_section(text)
    if package:
        match = re.search(r'^version\s*=\s*"([^"]+)"', package, re.MULTILINE)
        if match:
            return match.group(1)
    return None


def _write_json_version(path: Path, version: str) -> None:
    """Rewrite the version in place.

    Re-serialising the JSON would reflow every inline array and decode every
    escape sequence in the file, turning a one-word version bump into a diff
    nobody wants to review. The files have exactly one ``"version"`` key, so a
    targeted substitution is both safe and byte-preserving everywhere else.
    """
    text = path.read_text(encoding="utf-8")
    new_text, count = re.subn(
        r'("version"\s*:\s*")([^"]+)(")',
        lambda m: f"{m.group(1)}{version}{m.group(3)}",
        text,
        count=1,
    )
    if count != 1:
        sys.exit(f"no version key found in {path.relative_to(ROOT)}")
    path.write_text(new_text, encoding="utf-8")


def _write_toml_version(path: Path, version: str) -> None:
    text = path.read_text(encoding="utf-8")
    new_text, count = re.subn(
        r'(^version\s*=\s*")([^"]+)(")',
        lambda m: f"{m.group(1)}{version}{m.group(3)}",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if count != 1:
        sys.exit(f"no version line found in {path.relative_to(ROOT)}")
    path.write_text(new_text, encoding="utf-8")


def _all_versions() -> dict[str, str | None]:
    found: dict[str, str | None] = {"VERSION": read_version()}
    for path in JSON_TARGETS:
        found[str(path.relative_to(ROOT))] = _read_json_version(path)
    for path in TOML_TARGETS:
        found[str(path.relative_to(ROOT))] = _read_toml_version(path)
    match = re.search(r'^appVersion: "([^"]+)"', CHART.read_text(), re.MULTILINE)
    found["Helm appVersion"] = match[1] if match else None
    return found


def cmd_show() -> int:
    print(read_version())
    return 0


def release_notes(version: str, changelog: str) -> str:
    """Include the operator steps even when changes landed directly on main."""
    parse(version)
    entries = []
    for section in re.split(r"^## ", changelog, flags=re.MULTILINE)[1:]:
        heading, _, body = section.partition("\n")
        if heading.split(" ", 1)[0] == f"[{version}]":
            entries.append(body.strip())
    if len(entries) != 1 or "### Upgrade notes" not in entries[0].splitlines():
        raise ValueError(
            f"Expected one changelog entry with upgrade notes for {version}"
        )
    base = f"https://github.com/luebke-dev/streamarr/blob/v{version}/"
    return re.sub(
        r"\]\((?=(?:docs|apps|deployment|services)/)", f"]({base}", entries[0]
    )


def cmd_check() -> int:
    version = read_version()
    parse(version)

    failures: list[str] = []
    for name, found in _all_versions().items():
        if found is None:
            failures.append(f"{name}: no version found")
        elif found != version:
            failures.append(f"{name}: {found} != {version}")

    for path in LOCKS:
        if LOCK_PATTERN.findall(path.read_text()) != [lock_version(path, version)]:
            failures.append(f"{path.relative_to(ROOT)}: stale product version")

    # A tag is the other place the version is stated, so it has to agree too.
    tag = (sys.argv[2] if len(sys.argv) > 2 else "").strip()
    if not tag:
        import os

        tag = os.environ.get("GITHUB_REF", "").removeprefix("refs/tags/")
    if tag.startswith("v") and tag[1:] != version:
        failures.append(f"tag {tag} != VERSION {version}")

    if failures:
        print(f"version mismatch (VERSION says {version}):", *failures, sep="\n  ")
        return 1

    print(f"OK: every manifest says {version}")
    return 0


def cmd_set(new_version: str) -> int:
    parse(new_version)
    previous = read_version()
    updates = {}
    for path in LOCKS:
        text = path.read_text()
        matches = list(LOCK_PATTERN.finditer(text))
        if len(matches) != 1:
            sys.exit(f"Expected exactly one streamarr package in {path}")
        start, end = matches[0].span(1)
        updates[path] = text[:start] + lock_version(path, new_version) + text[end:]
    for path, text in updates.items():
        path.write_text(text)
    CHART.write_text(
        re.sub(
            r"^appVersion: .*$",
            f'appVersion: "{new_version}"',
            CHART.read_text(),
            flags=re.MULTILINE,
        )
    )
    VERSION_FILE.write_text(f"{new_version}\n", encoding="utf-8")
    for path in JSON_TARGETS:
        _write_json_version(path, new_version)
    for path in TOML_TARGETS:
        _write_toml_version(path, new_version)

    internal = []
    for path in INTERNAL:
        if path.exists():
            internal.append(f"{path.relative_to(ROOT)} @ {_read_toml_version(path)}")
    print(f"{previous} -> {new_version}")
    for name, found in _all_versions().items():
        print(f"  {name}: {found}")
    if internal:
        print("left alone (internal, not shipped):")
        for line in internal:
            print(f"  {line}")
    print("Next, review the changes, commit and tag v" + new_version)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in {"-h", "--help", "help"}:
        print(__doc__)
        return 0 if len(argv) > 1 else 2
    command = argv[1]
    if command == "channels":
        print(" ".join(channels(read_version(), sys.stdin.read().splitlines())))
        return 0
    if command == "show":
        return cmd_show()
    if command == "notes":
        print(release_notes(read_version(), (ROOT / "CHANGELOG.md").read_text()))
        return 0
    if command == "check":
        return cmd_check()
    if command == "next" and len(argv) == 3:
        return cmd_set(next_version(read_version(), argv[2], date.today()))
    if command == "set":
        if len(argv) < 3:
            sys.exit("usage: tools/release/version.py set 2026.3.0")
        return cmd_set(argv[2])
    sys.exit(f"unknown command: {command}")


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv))
    except ValueError as exc:
        sys.exit(str(exc))
