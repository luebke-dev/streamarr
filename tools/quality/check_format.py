"""Read-only formatting checks. Enforce clean files without reformatting legacy ones."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path.cwd()
UI = ROOT / "apps/client"
PRETTIER = UI / "node_modules/.bin/prettier"


def mismatches(tool: str, paths: list[Path], cwd: Path) -> set[Path]:
    if tool == "python":
        command = [
            ROOT / "apps/server/.venv/bin/ruff",
            "format",
            "--check",
            "--output-format=json",
            "--config",
            ROOT / "apps/server/pyproject.toml",
        ]
    elif tool == "ui":
        command = [PRETTIER, "--list-different", "--config", UI / ".prettierrc.json"]
    else:
        command = [
            "rustfmt",
            "--check",
            "--files-with-diff",
            "--config",
            "skip_children=true",
            "--edition",
            tool,
        ]
    result = subprocess.run(
        [*command, *paths], check=False, cwd=cwd, stdout=subprocess.PIPE, text=True
    )
    if result.returncode == 0:
        return set()
    if tool == "python" and result.returncode == 1:
        # Ruff 0.17 reports diagnostics rather than "Would reformat: <path>".
        diagnostics = json.loads(result.stdout)
        if any(item["code"] != "unformatted" for item in diagnostics):
            sys.exit(f"Unexpected Ruff diagnostic: {result.stdout[:300]}")
        files = [item["filename"] for item in diagnostics]
    else:
        files = result.stdout.splitlines()
    changed = {
        Path(os.path.relpath(name, cwd)) if os.path.isabs(name) else Path(name)
        for name in files
    }.intersection(paths)
    if result.returncode != 1 or not changed:
        sys.exit(f"{tool} formatter failed: {result.stdout[:300]}")
    return changed


def staged_renames() -> dict[Path, Path]:
    """Use the original blob as the formatting baseline after a Git move."""
    output = subprocess.check_output(
        ["git", "diff", "--cached", "--name-status", "-z", "-M", "--diff-filter=R"]
    )
    fields = iter(os.fsdecode(output).split("\0")[:-1])
    renames = {}
    for _status in fields:
        source, target = Path(next(fields)), Path(next(fields))
        if source.suffix == target.suffix:
            renames[target] = source
    return renames


def check(tool: str, paths: list[Path]) -> set[Path]:
    changed = mismatches(tool, paths, ROOT)
    if not changed:
        return set()
    # Batch old versions in a separate directory. Never modify the worktree or index.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        previous = []
        renamed = staged_renames()
        for path in changed:
            old = subprocess.run(
                [
                    "git",
                    "cat-file",
                    "blob",
                    f"HEAD:{renamed.get(path, path).as_posix()}",
                ],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            if old.returncode == 0:
                target = base / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(old.stdout)
                previous.append(path)
        if previous:
            changed -= mismatches(tool, previous, base)
    return changed


def main(args: list[str]) -> int:
    if args[0] == "--eslint":
        return subprocess.call(
            [
                "node_modules/.bin/eslint",
                "--",
                *(Path(p).relative_to("apps/client") for p in args[1:]),
            ],
            cwd=UI,
        )
    groups: dict[str, list[Path]] = {}
    for arg in args:
        path = Path(arg)
        if path.is_absolute() or ".." in path.parts or path.is_symlink():
            sys.exit(f"Invalid source path: {path}")
        tool = {".py": "python", ".rs": "2021"}.get(path.suffix, "ui")
        groups.setdefault(tool, []).append(path)
    failed = False
    for tool, paths in groups.items():
        for path in sorted(check(tool, paths)):
            failed = True
            print(f"Formatting required ({tool}): {path}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
