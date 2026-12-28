"""Portable programs and runtimes. Firmware, keys and games are never fetched here."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tarfile
import zipfile
from pathlib import Path

from ..launchers import proton
from ..launchers.install import SetupError
from ..launchers.recipes import Installer
from .download import MAX_PACKAGE, download


def _proton(
    build: proton.Build,
    digest: str,
    tree: str,
    runtime_digest: str,
    runtime_tree: str,
) -> tuple[Installer, Installer]:
    runtime_id = build.platform.split("_platform_")[1]
    return (
        Installer(
            "https://github.com/GloriousEggroll/proton-ge-custom/releases/download/"
            f"GE-Proton{build.version}/{build.ge}.tar.gz",
            digest,
            "runtime",
            (f"{build.ge}/proton",),
            ("release-assets.githubusercontent.com",),
            tree_digest=tree,
        ),
        Installer(
            "https://repo.steampowered.com/"
            f"steamrt{runtime_id.split('.')[0]}/images/{runtime_id}/{build.runtime}.tar.xz",
            runtime_digest,
            "runtime",
            (f"{build.runtime}/_v2-entry-point",),
            tree_digest=runtime_tree,
        ),
    )


PROTON_PACKAGES = {
    proton.DEFAULT: _proton(
        proton.DEFAULT,
        "7a5212a5ef8329daebd726afa45db6281f8e9d7d7b1f9da17db3020f8c22bff1",
        "4be0d91cf0a460d4766d5f586f49a712a9cb3d8f6477d499e9ac9dfab8976ee2",
        "44ac1a893aab6d8b602e08f36e857c1aaae268a7842731683b09db83dc627f24",
        "f1eec059b50e4529187c9457c9b8209b8b2b066fb62dc4d67f9b051d3b99f051",
    ),
    proton.SNIPER: _proton(
        proton.SNIPER,
        "4c5cc46e7f1af53f610e02c60bc9470db0d82e072b0072372ef588a82c4de316",
        "a2ecad7b5ca0d0d5a9fc8a193b442fe25041575897529dee1b3348c4eaffc8c9",
        "9dc42df7e39c751017b19f7e7bca13bbc500f9d54c48abe1184225dfbcec8d4b",
        "abe5651f923e9e738687f09a610b7d9673f1416d202a37865090dbad50282b2d",
    ),
}
_RUNTIME_LIMIT = 2 * 1024**3
_RUNTIME_MEMBERS = 16000
PROGRAMS = {
    "switch": Installer(
        "https://git.ryujinx.app/projects/Ryubing/releases/download/1.4.0/ryujinx-1.4.0-linux_x64.tar.gz",
        "a1fba9f2036af5bb8550b92b8aeaf3e5aba3ff5cdab9438bc64236a19307eeb9",
        "tar",
        ("publish/Ryujinx",),
        tree_digest="7370aaf628f94d5a0499e92b211ba75c5801fbec85008aaa592ebce69a8565a7",
    ),
    "xvalkyrie": Installer(
        "https://github.com/sammwyy/xvalkyrie/releases/download/0.1.0/XValkyrie-Win-x86_64-Portable.zip",
        "ca819a7ae293a23e95059b5323a4cf3c88c2fde2b2c951a192eaf9b9f89864c6",
        "zip",
        ("xvboot.exe", "xvalkyrie.exe"),
        ("release-assets.githubusercontent.com",),
        tree_digest="80ac84d5f507219fdac39eb462a4c8c5af24e8ea64fb386c586aa01fb17d2d20",
    ),
}


def verified_tree(spec: Installer, folder: Path) -> bool:
    """Check all program files, adjacent libraries and notices on each use."""
    runtime = spec.package == "runtime"
    remaining = _RUNTIME_LIMIT if runtime else MAX_PACKAGE
    checksum = hashlib.sha256()
    files = []
    for index, path in enumerate(folder.rglob("*")):
        if index >= (_RUNTIME_MEMBERS if runtime else 128):
            return False
        if path.is_symlink():
            if not runtime or not path.resolve().is_relative_to(folder.resolve()):
                return False
            files.append(path.relative_to(folder).as_posix())
            continue
        if path.is_dir():
            continue
        remaining -= path.stat().st_size
        if not path.is_file() or remaining < 0:
            return False
        files.append(path.relative_to(folder).as_posix())
    for name in sorted(files):
        path = folder / name
        if path.is_symlink():
            payload = hashlib.sha256(b"link:" + os.readlink(path).encode()).digest()
        else:
            with path.open("rb") as stream:
                payload = hashlib.file_digest(stream, "sha256").digest()
        checksum.update(name.encode() + b"\0" + payload)
    return checksum.hexdigest() == spec.tree_digest and all(
        name in files for name in spec.executables
    )


def _output(folder: Path, name: str, remaining: int) -> Path:
    path = Path(name)
    if (
        not path.parts
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in name
        or remaining < 0
    ):
        raise SetupError("Unsafe emulator archive.")
    target = folder / path
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _unpack_zip(archive: Path, folder: Path) -> None:
    remaining = MAX_PACKAGE
    with zipfile.ZipFile(archive) as source:
        for i, member in enumerate(source.infolist()):
            if i >= 128 or stat.S_ISLNK(member.external_attr >> 16):
                raise SetupError("Invalid emulator package.")
            if member.is_dir():
                continue
            remaining -= member.file_size
            target = _output(folder, member.filename, remaining)
            with source.open(member) as stream, target.open("xb") as out:
                shutil.copyfileobj(stream, out)


def _unpack_tar(archive: Path, folder: Path, runtime: bool) -> None:
    remaining = _RUNTIME_LIMIT if runtime else MAX_PACKAGE
    with tarfile.open(archive) as source:
        for index, item in enumerate(source):
            if index >= (_RUNTIME_MEMBERS if runtime else 128):
                raise SetupError("Too many files in runner archive.")
            if not (item.isdir() or item.isreg() or (runtime and item.issym())):
                raise SetupError("Invalid runner archive.")
            remaining -= item.size
            if (
                remaining < 0
                or item.name.startswith("/")
                or ".." in Path(item.name).parts
            ):
                raise SetupError("Unsafe runner archive.")
            source.extract(item, folder, filter="data")


def prepare_program(spec: Installer, folder: Path) -> None:
    archive = folder / "download"
    download(spec, archive, 768 * 1024**2 if spec.package == "runtime" else MAX_PACKAGE)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != spec.sha256:
            raise SetupError("Unexpected package version. Check for a runner update.")
    try:
        if spec.package == "zip":
            _unpack_zip(archive, folder)
        else:
            _unpack_tar(archive, folder, spec.package == "runtime")
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, RuntimeError) as exc:
        raise SetupError("Damaged runner archive.") from exc
    archive.unlink()
