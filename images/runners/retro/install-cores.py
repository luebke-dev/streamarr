"""Build the redistributable subset offline with its corresponding source."""

import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SOURCES = json.loads(Path("sources.json").read_text())
OUTPUT = Path("/out")
ARCHIVES = Path("/archives")


def fetch(name):
    target = ARCHIVES / (name + ".tar.gz")
    subprocess.run(
        [
            "curl",
            "--proto",
            "=https",
            "--fail",
            "--silent",
            "--show-error",
            "--retry",
            "4",
            "--retry-all-errors",
            "--connect-timeout",
            "18",
            "--max-time",
            "180",
            "--output",
            str(target),
            SOURCES[name]["url"],
        ],
        check=True,
    )


def unpack(name, work):
    source = SOURCES[name]
    archive = ARCHIVES / (name + ".tar.gz")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != source["sha256"]:
            raise ValueError(f"{name}: source checksum mismatch")
    with tarfile.open(archive) as tar:
        tar.extractall(work, filter="data")
    (root,) = work.iterdir()
    for filename in source["omit"]:
        target = root / filename
        if not target.resolve().is_relative_to(root) or target.is_symlink():
            raise ValueError(f"{name}: unsafe source path")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    for path in root.rglob("*"):
        if path.suffix.lower() in {
            ".bin",
            ".rom",
            ".iso",
            ".gb",
            ".gbc",
            ".gba",
            ".nes",
            ".n64",
            ".wav",
        }:
            raise ValueError(f"{name}: unexpected binary in source {path.name}")
        if path.is_file() and path.name.lower().startswith(
            ("copying", "license", "licence", "notice", "copyright")
        ):
            target = OUTPUT / "licenses" / name / path.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    if not (OUTPUT / "licenses" / name).is_dir():
        raise ValueError(f"{name}: no licence found")
    with tarfile.open(OUTPUT / "sources" / f"{name}.tar.gz", "w:gz") as tar:
        tar.add(root, arcname=name)
    return root


def compile_core(name):
    print("Building", name, flush=True)
    with tempfile.TemporaryDirectory() as work:
        root = unpack(name, Path(work))
        recipe = root / SOURCES[name]["makefile"]
        if recipe.name == "CMakeLists.txt":
            subprocess.run(
                [
                    "cmake",
                    "-B",
                    "out",
                    "-G",
                    "Ninja",
                    "-DCMAKE_BUILD_TYPE=Release",
                    "-DBUILD_LIBRETRO=ON",
                    "-DBUILD_QT=OFF",
                    "-DBUILD_SDL=OFF",
                    "-DBUILD_GL=OFF",
                    "-DBUILD_GLES2=OFF",
                    "-DBUILD_GLES3=OFF",
                    "-DUSE_FFMPEG=OFF",
                    "-DUSE_DISCORD_RPC=OFF",
                ],
                cwd=root,
                check=True,
            )
            subprocess.run(
                [
                    "cmake",
                    "--build",
                    "out",
                    "--target",
                    name + "_libretro",
                    "--parallel",
                    "3",
                ],
                cwd=root,
                check=True,
            )
        else:
            subprocess.run(
                [
                    "make",
                    "-j3",
                    "-f",
                    recipe.name,
                    "platform=unix",
                    "GIT_VERSION=unknown",
                ],
                cwd=recipe.parent,
                check=True,
            )
        library = name + "_libretro.so"
        (result,) = root.rglob(library)
        shutil.copyfile(result, OUTPUT / "cores" / library)


if __name__ == "__main__":
    if sys.argv[1:] == ["fetch"]:
        ARCHIVES.mkdir()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, SOURCES))
    elif sys.argv[1:] == ["build"]:
        for folder in ("sources", "cores", "licenses"):
            (OUTPUT / folder).mkdir(parents=True)
        for core in SOURCES:
            compile_core(core)
    else:
        raise SystemExit("Expected fetch or build")
