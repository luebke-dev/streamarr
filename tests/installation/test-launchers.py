"""Exercise the real image entrypoints with synthetic libraries, offline."""

import argparse
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

BUILDER = Path(__file__).resolve().parents[2] / "images/launchers/build.py"

# Replace the store entrypoint so no launcher, login or GPU is needed. The
# original Streamarr wrapper must forward the argument and start the reader.
PROBE = """#!/usr/bin/python3 -I
import hashlib, json, os, sys, time
from pathlib import Path
assert sys.argv[1:] == ["probe"]
path = Path("/run/streamarr-launcher/games.json")
for _ in range(80):
    if path.exists():
        break
    time.sleep(0.1)
if path.exists():
    assert path.stat().st_uid == 1000 and path.stat().st_mode & 0o777 == 0o640
agent = Path("/opt/streamarr/agent.pyz")
print(json.dumps([hashlib.sha256(agent.read_bytes()).hexdigest(),
                  json.loads(path.read_bytes()) if path.exists() else None]))
"""


def fixtures(home: Path) -> None:
    def write(name: str, data: str = "") -> None:
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)

    write(
        ".local/share/Steam/steamapps/appmanifest_123.acf",
        '"AppState" { "appid" "123" "name" "Fixture" "StateFlags" "4" }',
    )
    write(".local/share/lutris/pga.db")
    db = sqlite3.connect(home / ".local/share/lutris/pga.db")
    try:
        with db:
            db.execute(
                "CREATE TABLE games (id integer primary key, name, slug, installed)"
            )
            db.execute("INSERT INTO games VALUES (123, 'Fixture', 'fixture', 1)")
    finally:
        db.close()
    write(
        ".config/legendary/installed.json",
        '{"fixture":{"title":"Fixture","install_path":"/home/retro/ROMs"}}',
    )
    write(".local/share/PrismLauncher/instances/test/instance.cfg", "name=Fixture")
    write(".local/share/PrismLauncher/instances/test/mmc-pack.json", "{}")
    write("ROMs/nes/Fixture.nes")
    write(
        ".config/retroarch/playlists/Test.lpl",
        '{"items":[{"path":"/home/retro/ROMs/nes/Fixture.nes"}]}',
    )
    # The unprivileged probe must be able to enter the fixture even with umask 077.
    home.chmod(0o755)
    for path in home.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)


def probe(engine: str, folder: Path, image: str, key: str) -> tuple[str, dict | None]:
    result = subprocess.check_output(
        [
            engine,
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user=1000:1000",
            "--pids-limit=32",
            "--memory=192m",
            "--tmpfs=/run/streamarr-launcher:rw,nosuid,nodev,noexec,size=2m,mode=0777",
            "-v",
            f"{folder}/home:/home/retro:ro,Z",
            "-v",
            f"{folder}/entrypoint.sh:/entrypoint.sh:ro,Z",
            "-e",
            f"STREAMARR_LAUNCHER={key}",
            image,
            "probe",
        ],
        timeout=30,
    )
    digest, report = json.loads(result)
    return digest, report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("docker", "podman"), default="docker")
    parser.add_argument("launchers", nargs="*")
    args = parser.parse_args()
    targets = json.loads(
        subprocess.check_output(
            [sys.executable, "-B", BUILDER, "--matrix", *args.launchers]
        )
    )["include"]
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        fixtures(folder / "home")
        entry = folder / "entrypoint.sh"
        entry.write_text(PROBE)
        entry.chmod(0o755)
        digests = set()
        for target in targets:
            for key in target["profiles"]:
                digest, row = probe(args.engine, folder, target["image"], key)
                digests.add(digest)
                assert row and row["launcher"] == key, (key, row)
                assert [game["title"] for game in row["games"]] == ["Fixture"], (
                    key,
                    row,
                )
                print(key, "OK", flush=True)
        assert len(digests) == 1, "Expected the same agent in every runtime"
        first = targets[0]
        wrong_runtime = "lutris" if first["runtime"] == "steam" else "steam"
        for key in ("", "unknown", wrong_runtime):
            _, report = probe(args.engine, folder, first["image"], key)
            assert report is None, (key, report)
        print(
            "Shared agent verified. Direct games and invalid profiles wrote no reports."
        )


if __name__ == "__main__":
    main()
