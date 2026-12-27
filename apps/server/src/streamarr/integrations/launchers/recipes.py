"""First-party downloads pinned when building the runner. No URLs from clients."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Installer:
    url: str
    sha256: str
    package: Literal["steam", "archive", "appimage", "exe", "msi"]
    executables: tuple[str, ...]
    redirects: tuple[str, ...] = ()
    # Offset of the SquashFS payload in this exact, checksum-pinned AppImage.
    squashfs_offset: int | None = None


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
    "epic-games-store": Installer(
        "https://launcher-public-service-prod06.ol.epicgames.com/launcher/api/installer/download/EpicGamesLauncherInstaller.msi",
        "d55d79710edfeaa107a62f2ea007bec1eeeac8b715a43c2ba3858eec7bc60337",
        "msi",
        (
            "Program Files (x86)/Epic Games/Launcher/Portal/Binaries/Win64/EpicGamesLauncher.exe",
            "Program Files (x86)/Epic Games/Launcher/Portal/Binaries/Win32/EpicGamesLauncher.exe",
        ),
        ("epicgames-download1.akamaized.net",),
    ),
    "gog-galaxy": Installer(
        "https://webinstallers.gog-statics.com/download/GOG_Galaxy_2.0.exe",
        "826eef5ab19f127a77e79719a5af515d6a6c1ff6d4bf664dbf868a19e6d4287d",
        "exe",
        ("Program Files (x86)/GOG Galaxy/GalaxyClient.exe",),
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
    "heroic": Installer(
        "https://github.com/Heroic-Games-Launcher/HeroicGamesLauncher/releases/download/v2.22.4/Heroic-2.22.4-linux-x86_64.AppImage",
        "1664fc3c8e746325f049273272a0eae5a7f653bd3eb4534c2e2a26ef90086e99",
        "appimage",
        ("AppRun",),
        ("release-assets.githubusercontent.com",),
        squashfs_offset=188392,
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
