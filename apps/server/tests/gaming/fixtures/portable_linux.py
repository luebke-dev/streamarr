"""Exercise the Linux agent in the common runner base using a local C compiler.

Use the same server venv as offline_setup.py. The optional local image must
already be present. All directories used in the test are temporary.
"""

import argparse
import concurrent.futures
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from offline_setup import (
    HERE,
    Draft,
    Plan,
    dependency,
    isolated_run,
    prepare,
    recipe,
    storage,
)


def portable(folder, image, compiler, version):
    package = folder / f"portable{version}"
    (package / "bin").mkdir(parents=True)
    (package / "Data/Preferences/Nested").mkdir(parents=True)
    (package / "Data/Preferences/Nested/player.xml").write_text("0")
    (package / "Data/camera.dat").write_text("0")
    (package / "Data" / "asset.bin").write_text(str(version))
    (package / "bin" / "settings.ini").write_text("0")
    binary = package / "bin" / "program"
    if version == 1:
        subprocess.run(
            [compiler, "-Wall", "-Werror", str(HERE / "portable.c"), "-o", str(binary)],
            check=True,
        )
    else:
        shutil.copyfile(folder / "portable1/bin/program", binary)
    source, manifest = storage.inspect_package(package, None, library=folder)
    plan = Plan(method="portable", runner="linux", trusted=True, verified_list=True)
    job = SimpleNamespace(
        guid=uuid4(),
        attempt=uuid4(),
        source_path=source,
        manifest=manifest,
        plan={**plan.model_dump(), "image": image},
        components=[],
        evidence={},
    )
    job.evidence["version"] = storage.stage(job, library=folder)
    draft = Draft(
        executable="bin/program",
        arguments=["two words"],
        saves=["Data/Save"],
        mods=["Data/Mods"],
        writable=["Data/Preferences", "Data/camera.dat"],
        initialize=[dependency("bin/program", "prepare")],
    )
    recipe.draft_profile(job, draft)
    return job


def run(folder, image, compiler):
    test = prepare(folder)
    first = portable(folder, image, compiler, 1)
    homes = {key: folder / key for key in ["A", "B"]}
    for home in homes.values():
        home.mkdir(mode=0o700)

    def play(job, seat, expected, **flags):
        env = {**job.profile["env"], "TEST_SEAT": seat, **flags}
        result = isolated_run(test, job, env, "play", home=homes.get(seat))
        asset = storage.folder(job.attempt, setup=False) / "files/Data/asset.bin"
        output, *interval = result.splitlines()
        assert output == f"{asset.stat().st_ino} {expected}", result
        if interval:
            return tuple(map(int, interval[0].split()))

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        host = pool.submit(play, first, "A", "1--0", TEST_HOLD="1")
        for _ in range(120):
            if (homes["A"] / "running").is_file() or host.done():
                break
            time.sleep(0.1)
        if host.done():
            host.result()
        assert (homes["A"] / "running").is_file()
        try:
            others = [
                pool.submit(play, first, seat, "1--0", TEST_OVERLAP="1")
                for seat in "BCD"
            ]
            intervals = [other.result() for other in others]
            overlap = min(t[1] for t in intervals) - max(t[0] for t in intervals)
            assert overlap > 0 and not host.done()
            sys.stdout.write(
                f"Concurrent play on four seats for {overlap / 1e9:.2f} seconds\n"
            )
            try:
                play(first, "A", "1AAA")
            except subprocess.CalledProcessError as error:
                assert error.returncode == 1, error.returncode
                assert "Another game is using this profile." in error.stderr
                assert "Traceback" not in error.stderr
            else:
                raise AssertionError("The same profile is already in use")
            next_version = portable(folder, image, compiler, 2)
            play(next_version, "B", "2B-0")
            play(first, "B", "1BBB")
        finally:
            (homes["A"] / "resume").write_text("A")
            host.result()
    play(first, "C", "1--0")
    play(first, "A", "1AAA")
    play(first, "A", "1A-A", STREAMARR_MOD_GENERATION=str(uuid4()))
    play(first, "B", "1BBB")
    for job in [first, next_version]:
        root = storage.folder(job.attempt, setup=False) / "files"
        for row in job.evidence["version"]["files"]:
            assert storage.file_digest(root, row["path"]) == row["sha256"]
    sys.stdout.write(
        "OK Linux: 4 concurrent seats, one inode, persistent profiles, fresh guest, update and rollback, private files and folders, private mod reset, immutable builds\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="cc")
    parser.add_argument(
        "--image", default="ghcr.io/luebke-dev/streamarr-runner-base:main"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="streamarr-portable-") as root:
        run(Path(root), args.image, args.compiler)
