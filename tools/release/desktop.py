"""Sign the desktop packages from the tested build and create a Tauri manifest."""

import base64
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import version

CLIENT = version.ROOT / "apps/client"
SHELL = CLIENT / "src-tauri"
TARGETS = json.loads((SHELL / "update-targets.json").read_text())
REPOSITORY = "luebke-dev/streamarr"


def package_names(release: str) -> dict[str, str]:
    version.parse(release)
    return {
        **{key: template.format(version=release) for key, template in TARGETS.items()},
        "linux-x86_64-flatpak": f"Streamarr_{release}_x86_64.flatpak",
    }


def artifact(builds: Path, target: str, name: str) -> Path:
    platform = target.split("-")[0]
    sources = list((builds / f"streamarr-{platform}").rglob(name))
    if len(sources) != 1:
        raise ValueError(f"Expected one {name}")
    source = sources[0]
    if (
        not source.is_file()
        or source.stat().st_size == 0
        or source.is_symlink()
        or not source.resolve().is_relative_to(builds.resolve())
    ):
        raise ValueError(f"Invalid installer {name}")
    return source


def collect(builds: Path, output: Path, release: str) -> None:
    """Only copy the named packages. Do not execute anything in a build artifact."""
    for target, name in package_names(release).items():
        shutil.copyfile(artifact(builds, target, name), output / name)


def verify(package: Path, signature: str, public_key: str, release: str) -> None:
    """Check the signature with the public key embedded in the installed app."""
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "key.pub"
        sig = Path(tmp) / "package.minisig"
        key.write_bytes(base64.b64decode(public_key, validate=True))
        sig.write_bytes(base64.b64decode(signature, validate=True))
        comment = subprocess.check_output(
            ["minisign", "-VQ", "-m", package, "-p", key, "-x", sig], text=True
        ).strip()
    fields = comment.split("\t")
    if f"version:{release}" not in fields or f"file:{package.name}" not in fields:
        raise ValueError("Unexpected signed version or filename")


def sign(
    output: Path,
    release: str,
    public_key: str,
    private_key: str,
    password: str,
) -> None:
    if not private_key or not password:
        raise ValueError("Tauri signing credentials are missing")
    platforms = {}
    for target, name in package_names(release).items():
        package = output / name
        subprocess.run(
            [
                CLIENT / "node_modules/.bin/tauri",
                "signer",
                "sign",
                "--app-version",
                release,
                package,
            ],
            env={
                "PATH": os.environ["PATH"],
                "TAURI_SIGNING_PRIVATE_KEY": private_key,
                "TAURI_SIGNING_PRIVATE_KEY_PASSWORD": password,
            },
            stdout=subprocess.DEVNULL,
            check=True,
        )
        signature = (output / f"{name}.sig").read_text().strip()
        verify(package, signature, public_key, release)
        # A standalone Flatpak is signed like every installer, but only Flatpak
        # can replace a deployed application inside its sandbox.
        if target not in TARGETS:
            continue
        platforms[target] = {
            "url": f"https://github.com/{REPOSITORY}/releases/download/v{release}/{name}",
            "signature": signature,
        }
    data = {"version": release, "platforms": platforms}
    (output / "latest.json").write_text(json.dumps(data, indent=2) + "\n")


def main() -> None:
    release = version.read_version()
    if (
        os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
        or os.environ.get("GITHUB_REF") != f"refs/tags/v{release}"
    ):
        raise ValueError("Desktop signing requires a matching Streamarr version tag")
    config = json.loads((SHELL / "tauri.conf.json").read_text())
    if config["version"] != release:
        raise ValueError("Desktop version mismatch")
    private_key = os.environ.pop("TAURI_SIGNING_PRIVATE_KEY")
    password = os.environ.pop("TAURI_SIGNING_PRIVATE_KEY_PASSWORD")
    output = Path("signed")
    output.mkdir()
    collect(Path("builds"), output, release)
    sign(output, release, config["plugins"]["updater"]["pubkey"], private_key, password)


if __name__ == "__main__":
    main()
