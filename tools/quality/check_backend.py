"""Block new backend diagnostics using the same installed tools for both revisions."""

import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2] / "apps/server"


def diagnostics(tool: str, folder: Path) -> Counter[tuple[str, str, str]]:
    args = {
        "mypy": ["--no-error-summary", "-O", "json", "src"],
        "ruff": ["check", "--output-format=json", "tests", "migrations"],
    }
    result = subprocess.run(
        [sys.executable, "-m", tool, *args[tool]],
        check=False,
        cwd=folder,
        stdout=subprocess.PIPE,
        text=True,
    )
    if result.returncode not in (0, 1):
        result.check_returncode()
    rows = (
        (json.loads(line) for line in result.stdout.splitlines() if line.strip())
        if tool == "mypy"
        else json.loads(result.stdout)
    )
    findings = Counter()
    for row in rows:
        if row.get("severity") == "note":
            continue
        path = Path(row["file" if tool == "mypy" else "filename"])
        relative = path.relative_to(folder) if path.is_absolute() else path
        findings[str(relative), row["code"], row["message"]] += 1
    if result.returncode != int(bool(findings)):
        raise RuntimeError(f"Unexpected {tool} result (exit {result.returncode})")
    return findings


def check(base: Path, head: Path) -> bool:
    ok = True
    for tool in ("ruff", "mypy"):
        before = diagnostics(tool, base)
        current = diagnostics(tool, head)
        # Match by file + diagnostic, even if an unrelated edit moved its line.
        new = current - before
        print(
            f"{tool}: {before.total()} previously, {current.total()} now, {new.total()} new"
        )
        if new:
            ok = False
            for (file, code, message), count in sorted(new.items()):
                print(f"  {file}  [{code}] {message} ({count} new)")
    return ok


def main(base: str) -> bool:
    if not base or base == "0" * 40:
        base = "HEAD^"
    elif not re.fullmatch(r"[a-f0-9]{40}", base):
        raise ValueError("Expected the base commit SHA")
    archive = subprocess.check_output(
        [
            "git",
            "archive",
            "--format=tar",
            f"{base}:apps/server",
            "src",
            "tests",
            "migrations",
            "pyproject.toml",
        ],
        cwd=SERVER.parents[1],
    )
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(archive)) as files:
            files.extractall(tmp, filter="data")
        return check(Path(tmp).resolve(), SERVER)


if __name__ == "__main__":
    sys.exit(0 if main(sys.argv[1]) else 1)
