"""Bundle the compiled app for Debian, RPM, AppImage and standalone installs."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import desktop, version


def package_versions(release: str) -> tuple[str, str, str]:
    # Older installs used a literal "-beta.N" in Version, which both package
    # managers consider newer than the final release. Epoch 1 migrates them once.
    year, month, patch, sequence = version.parse(release)
    base = f"{year}.{month}.{patch}"
    if sequence == version.FINAL:
        return f"1:{base}", base, "1"
    stage = release.split("-", 1)[1]
    return f"1:{base}~{stage}", base, f"0.{stage}"


def set_deb_version(package: Path, expected: str, new: str) -> None:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "package"
        subprocess.run(["dpkg-deb", "--raw-extract", package, root], check=True)
        control = root / "DEBIAN/control"
        body = control.read_text()
        field = f"Version: {expected}\n"
        if body.count(field) != 1:
            raise ValueError("Unexpected Debian version")
        control.write_text(body.replace(field, f"Version: {new}\n"))
        subprocess.run(
            ["dpkg-deb", "--root-owner-group", "--build", root, package], check=True
        )


def main() -> None:
    release = version.read_version()
    deb_version, base, rpm_release = package_versions(release)
    names = desktop.package_names(release)
    target = Path(
        os.environ.get("CARGO_TARGET_DIR", desktop.SHELL / "target")
    ).resolve()
    binary = target / "release/Streamarr"
    bundle = binary.parent / "bundle"
    # Override only package metadata. The executable keeps the exact CalVer
    # embedded by the previous 'tauri build --no-bundle' step.
    rpm = {"epoch": 1, "release": rpm_release}
    config = {"version": base, "bundle": {"linux": {"rpm": rpm}}}
    subprocess.run(
        [
            desktop.CLIENT / "node_modules/.bin/tauri",
            "bundle",
            "--bundles",
            "deb,rpm,appimage",
            "--config",
            json.dumps(config),
        ],
        cwd=desktop.CLIENT,
        check=True,
    )
    deb = bundle / "deb" / desktop.package_names(base)["linux-x86_64-deb"]
    set_deb_version(deb, base, deb_version)
    deb.replace(deb.with_name(names["linux-x86_64-deb"]))
    package = bundle / "rpm" / f"Streamarr-{base}-{rpm_release}.x86_64.rpm"
    metadata = subprocess.check_output(
        ["rpm", "-qp", "--qf", "%{EPOCH}:%{VERSION}-%{RELEASE}", package], text=True
    )
    if metadata != f"1:{base}-{rpm_release}":
        raise ValueError("Unexpected RPM version")
    package.replace(package.with_name(names["linux-x86_64-rpm"]))
    image = bundle / "appimage" / desktop.package_names(base)["linux-x86_64-appimage"]
    with image.open("rb") as stream:
        header = stream.read(11)
    if not header.startswith(b"\x7fELF") or header[8:] != b"AI\x02":
        raise ValueError("Expected a type 2 AppImage")
    image.replace(image.with_name(names["linux-x86_64-appimage"]))
    if b"__TAURI_BUNDLE_TYPE_VAR_UNK" not in binary.read_bytes():
        raise ValueError("Invalid installer type for standalone Linux binary")
    portable = bundle / "portable" / names["linux-x86_64-portable"]
    portable.parent.mkdir(exist_ok=True)
    shutil.copy(binary, portable)


if __name__ == "__main__":
    main()
