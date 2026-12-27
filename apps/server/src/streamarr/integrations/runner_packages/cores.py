"""Verify the Libretro buildbot's signed Linux binaries before publication."""

from __future__ import annotations

import hashlib
import re
import shutil
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

from ..launchers.install import SetupError
from .download import MAX_PACKAGE, Source, download

_BASE = "https://buildbot.libretro.com/nightly/linux/x86_64/latest/"
# Official release verification keys only. See RetroArch core_signing_keys.h
# and core_signature.h. These are unrelated to console firmware keys.
_KEYS = (
    (
        "04f534748b009c942ec76a9ada57866b03c4768aaabeb6c29de039bd12c4405c15"
        "64454a94b2fbe94fe8ae48606a629961360508d0b87b37e8c7d3343c6ea15e2b"
    ),
    (
        "0495f969445ab4ec4fb6b10ccc18ae3184f93c9a2567a5c0fb795cebff642cb7ee"
        "6ed8a586d19299878ea7fbb5d9c085d938bf0cd62a6ec96e1b5eb758a518ce04"
    ),
)
_BAD = "Libretro did not provide a valid signature for this core."


def signed_digest(signature: bytes, filename: str) -> str:
    """Verify RACSIG01 with the standard library provider before trusting its hash."""
    name = filename.encode("ascii")
    if (
        len(signature) != 57 + len(name) + 64
        or signature[:8] != b"RACSIG01"
        or not any(signature[16:24])
        or signature[56] != len(name)
        or signature[57:-64] != name
    ):
        raise SetupError(_BAD)
    for encoded in _KEYS:
        point = bytes.fromhex(encoded)
        if hashlib.sha256(point).digest()[:8] != signature[8:16]:
            continue
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
        der = utils.encode_dss_signature(
            int.from_bytes(signature[-64:-32], "big"),
            int.from_bytes(signature[-32:], "big"),
        )
        try:
            key.verify(der, signature[:-64], ec.ECDSA(hashes.SHA256()))
        except InvalidSignature as exc:
            raise SetupError(_BAD) from exc
        return signature[24:56].hex()
    raise SetupError(_BAD)


@dataclass(frozen=True)
class Core:
    name: str
    # Freeze the first verified release for this runner contract. Bump only
    # after checking compatibility. No moving nightly lookup on game launch.
    version: str = "1"

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9_]{1,48}", self.name):
            raise SetupError("Invalid Libretro core name.")

    @property
    def key(self) -> str:
        value = f"libretro-linux-x86_64/{self.name}/{self.version}"
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    @property
    def filename(self) -> str:
        return f"{self.name}_libretro.so"

    def digest(self, folder: Path) -> str:
        signature = folder / "release.sig"
        if (
            not signature.is_file()
            or signature.is_symlink()
            or signature.stat().st_size > 512
        ):
            raise SetupError(_BAD)
        return signed_digest(signature.read_bytes(), self.filename)

    def stage(self, folder: Path) -> None:
        url = _BASE + self.filename
        download(Source(url + ".sig"), folder / "release.sig", 512)
        self.digest(folder)
        archive = folder / "core.zip"
        download(Source(url + ".zip"), archive)
        try:
            with zipfile.ZipFile(archive) as source:
                member = source.getinfo(self.filename)
                if member.file_size > MAX_PACKAGE or stat.S_ISLNK(
                    member.external_attr >> 16
                ):
                    raise SetupError("Invalid Libretro core.")
                # Copy only the expected binary. Archive paths and attributes
                # never participate in a filesystem operation.
                with (
                    source.open(member) as stream,
                    (folder / self.filename).open("xb") as target,
                ):
                    shutil.copyfileobj(stream, target)
        except (KeyError, zipfile.BadZipFile, RuntimeError) as exc:
            raise SetupError("Invalid Libretro archive.") from exc
        archive.unlink()
