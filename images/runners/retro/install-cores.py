"""Install the exact cores advertised by this runner. Fail on missing assets."""

import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def fetch(url, destination):
    subprocess.run(
        [
            "curl",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "-fsSL",
            "--retry",
            "5",
            "--retry-all-errors",
            "--connect-timeout",
            "18",
            "--max-time",
            "90",
            "--output",
            str(destination),
            url,
        ],
        check=True,
    )


def install(core):
    print("Installing", core, flush=True)
    lib = core + "_libretro.so"
    info = core + "_libretro.info"
    target = Path("/cores", lib)
    metadata = Path("/usr/lib/libretro", info)
    with tempfile.TemporaryDirectory() as work:
        source = Path(work, "core.zip")
        fetch(sys.argv[1] + "/" + lib + ".zip", source)
        with (
            zipfile.ZipFile(source) as archive,
            archive.open(lib) as data,
            target.open("wb") as out,
        ):
            shutil.copyfileobj(data, out)
        fetch(sys.argv[2] + "/" + info, metadata)
    if not target.stat().st_size or not metadata.stat().st_size:
        raise ValueError(f"Empty core or metadata for {core}")
    (metadata.parent / lib).symlink_to(target)


if __name__ == "__main__":
    manifest = json.loads(Path("/opt/streamarr/runner.json").read_text())
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(install, sorted(set(manifest["cores"].values()))))
