"""Pinned launcher and store tools. No URLs from clients."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Installer:
    url: str
    sha256: str
    package: Literal[
        "steam", "archive", "appimage", "exe", "tool", "zip", "tar", "runtime"
    ]
    executables: tuple[str, ...]
    redirects: tuple[str, ...] = ()
    # Offset of the SquashFS payload in this exact, checksum-pinned AppImage.
    squashfs_offset: int | None = None
    tree_digest: str | None = None

    @property
    def filename(self) -> str:
        return "payload.exe" if self.package == "exe" else "payload"


INSTALLERS = {
    "battlenet": Installer(
        "https://www.battle.net/download/getInstallerForGame?os=win&version=LIVE&gameProgram=BATTLENET_APP",
        "f4643a2086c0cecb1ab68cc601bf38c1a0a6f7ef5914ad03375cc9449385bec6",
        "exe",
        (
            "Program Files (x86)/Battle.net/Battle.net Launcher.exe",
            "Program Files (x86)/Battle.net/Battle.net.exe",
        ),
        (
            "eu.battle.net",
            "us.battle.net",
            "kr.battle.net",
            "tw.battle.net",
            "downloader.battle.net",
        ),
    ),
    "ea-app": Installer(
        "https://origin-a.akamaihd.net/EA-Desktop-Client-Download/installer-releases/EAappInstaller.exe",
        "1c308362f0f02c6cc68d338f5cc25e56fbb503729bd3c1294e159b53fe76cdca",
        "exe",
        ("Program Files/Electronic Arts/EA Desktop/EA Desktop/EADesktop.exe",),
    ),
    "ubisoft-connect": Installer(
        "https://static3.cdn.ubi.com/orbit/launcher_installer/UbisoftConnectInstaller.exe",
        "b8ea1cad19af2d73501d0e6cd808065003d327b99a6adf7496dee787ba6c9ddb",
        "exe",
        ("Program Files (x86)/Ubisoft/Ubisoft Game Launcher/UbisoftConnect.exe",),
    ),
    "rockstar-games-launcher": Installer(
        "https://gamedownloads.rockstargames.com/public/installer/Rockstar-Games-Launcher.exe",
        "4d032c062ed5374ac203a490ee17e3c60d90a29e67493dfde15499aa3998453f",
        "exe",
        ("Program Files/Rockstar Games/Launcher/Launcher.exe",),
    ),
    "epic": Installer(
        "https://github.com/legendary-gl/legendary/releases/download/0.21.1/legendary_linux_x64",
        "dbed33bbe96031e65858233e4badf0a1d401bb6cb0cc995d1237cf3a0c826a45",
        "tool",
        (),
        ("release-assets.githubusercontent.com",),
    ),
    "gog": Installer(
        "https://github.com/Heroic-Games-Launcher/heroic-gogdl/releases/download/v1.4.1/gogdl_linux_x86_64",
        "685d550ee0ccc509e368da375822a44226206ffe39c5ed1bb8967014aab3dd2c",
        "tool",
        (),
        ("release-assets.githubusercontent.com",),
    ),
    "amazon": Installer(
        "https://github.com/imLinguin/nile/releases/download/v1.2.0/nile_linux_x86_64",
        "d73519514df9d52c50c6feec629373cc3a0d9504e087b6c7372a8ca8a95e7bfe",
        "tool",
        (),
        ("release-assets.githubusercontent.com",),
    ),
    "steam": Installer(
        "https://repo.steampowered.com/steam/archive/stable/steam_latest.deb",
        "765aba9a0ed339a50226ceb614fcc9879a991ba184098bc8de920efb12c714a4",
        "steam",
        ("steam.sh",),
    ),
    "itchio": Installer(
        "https://github.com/itchio/itch/releases/download/v26.22.0/itch-v26.22.0-linux-amd64.tar.gz",
        "462408b2ef3dbebcd3c110040e0e58bd2ac8e12b0bd7995be87d393c6df0bda2",
        "archive",
        ("itch",),
        ("release-assets.githubusercontent.com",),
    ),
    "prismlauncher": Installer(
        "https://github.com/PrismLauncher/PrismLauncher/releases/download/12.0.0/PrismLauncher-Linux-x86_64.AppImage",
        "272c0a3278a8035dd3fcee9dc124783cc27d4c8b9f820684704034b0786b6863",
        "appimage",
        ("AppRun",),
        ("release-assets.githubusercontent.com",),
        squashfs_offset=442680,
    ),
}
