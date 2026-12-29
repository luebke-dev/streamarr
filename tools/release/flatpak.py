"""Wrap the tested portable Linux build in a standalone Flatpak bundle."""

import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path

from . import desktop, version

APP_ID = "dev.luebke.streamarr"
PORTABLE = "linux-x86_64-portable"
TARGET = "linux-x86_64-flatpak"


def prepare(builds: Path, root: Path, release: str) -> Path:
    binary = desktop.artifact(
        builds, PORTABLE, desktop.package_names(release)[PORTABLE]
    )
    shutil.copytree(desktop.SHELL / "flatpak", root)
    shutil.copyfile(binary, root / "Streamarr")
    shutil.copyfile(version.ROOT / "LICENSE", root / "LICENSE")
    shutil.copyfile(
        desktop.CLIENT / "public/icons/favicon-512x512.png", root / "streamarr.png"
    )
    info = root / f"{APP_ID}.metainfo.xml"
    info.write_text(
        info.read_text()
        .replace("@VERSION@", release)
        .replace("@DATE@", date.today().isoformat())
    )
    return root / f"{APP_ID}.yml"


def main() -> None:
    release = version.read_version()
    output = Path("flatpak")
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=".") as tmp:
        root = Path(tmp)
        manifest = prepare(Path("builds"), root / "src", release)
        repo = root / "repo"
        subprocess.run(
            [
                "flatpak-builder",
                "--disable-rofiles-fuse",
                "--default-branch=stable",
                f"--repo={repo}",
                root / "build",
                manifest,
            ],
            check=True,
        )
        subprocess.run(
            [
                "flatpak",
                "build-bundle",
                "--runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo",
                repo,
                output / desktop.package_names(release)[TARGET],
                APP_ID,
                "stable",
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
