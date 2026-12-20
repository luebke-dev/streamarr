"""Check the same commit format in prek and GitHub Actions."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

TYPES = "build chore ci docs feat fix perf refactor revert style test".split()
HEADER = re.compile(rf"(?:{'|'.join(TYPES)})(?:\([^()\s]+\))?!?: \S.*")


def valid(message: str) -> bool:
    lines = message.splitlines()
    return bool(
        lines
        and HEADER.fullmatch(lines[0])
        and (len(lines) == 1 or not lines[1].strip())
    )


def git(*args: str, data: bytes | None = None) -> str:
    return subprocess.check_output(["git", *args], input=data).decode(
        "utf-8", "replace"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("message", type=Path, nargs="?")
    source.add_argument("--range", nargs=2, metavar=("BASE", "HEAD"))
    args = parser.parse_args()
    if args.message:
        message = git("stripspace", "--strip-comments", data=args.message.read_bytes())
        if (
            message.startswith("Merge ")
            and Path(git("rev-parse", "--git-path", "MERGE_HEAD").strip()).is_file()
        ):
            return 0
        messages = [("commit", message)]
    else:
        base, head = args.range
        if not all(re.fullmatch(r"[a-f0-9]{40}", sha) for sha in (base, head)):
            parser.error("Expected two Git commit IDs")
        # A newly created main branch has no previous tip.
        revision = head if base == "0" * 40 else f"{base}..{head}"
        commits = git("rev-list", "--no-merges", revision).splitlines()
        messages = [
            (sha[:12], git("show", "-s", "--format=%B", sha)) for sha in commits
        ]
    failures = [name for name, message in messages if not valid(message)]
    if not failures:
        return 0
    print(
        f"Invalid Conventional Commit ({', '.join(failures)}).\n"
        "Use type(scope): description, e.g. fix(setup): keep library edits in the wizard\n"
        "Scope is optional. Use ! before the colon for breaking changes.\n"
        f"Types: {', '.join(TYPES)}. Leave a blank line before the body.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
