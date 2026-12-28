"""Game library plugin."""

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from streamarr.modules.gaming.services.game_platforms import (
    PC_PACKAGE,
    ROM_EXTENSIONS,
    SUPPORTED_PLATFORMS,
    emulator_file,
    is_non_game_path,
    is_xbox_manifest,
    pc_payload,
    platform_folder,
    platform_from_path,
    platform_from_release_title,
    platform_label,
    profile_for_platform,
)
from streamarr.modules.libraries.services.library_paths import library_file_stats
from streamarr.modules.libraries.types.base import LibraryBase

if TYPE_CHECKING:
    from streamarr.modules.media.models.media import MediaFile

logger = logging.getLogger(__name__)

_GAME_EXTENSIONS = {*ROM_EXTENSIONS, ".exe", ".msi"}


# Do not split up disc sets or executable trees. Only group independent ROMs.
_CARTRIDGES = frozenset(
    "nes snes n64 gb gbc gba ds dsi 3ds pokemini virtualboy genesis mastersystem "
    "sg1000 gamegear sega32x atari2600 atari5200 atari7800 jaguar lynx colecovision "
    "ngp ngpc wonderswan wonderswancolor".split()
)
_PART = re.compile(r"\b(?:disc|track|disk|cd|part)[\s._-]*[0-9]+\b", re.I)


def _title_folder(title: str) -> bool:
    return bool(
        title.strip()
        and not title.startswith(".")
        and not title.endswith((".", " "))
        and not re.search(r"[/\\\x00-\x1f]", title)
        and len(title.encode()) <= 210
    )


def _rom_destination(
    path: Path, root: Path, title: str, expected: str | None = None
) -> Path:
    slug = expected or platform_from_path(str(path))
    if slug in _CARTRIDGES and not _PART.search(path.name) and _title_folder(title):
        parent = root / "roms" / slug
        if slug == "genesis" and (root / "roms" / "megadrive").is_dir():
            parent = root / "roms" / "megadrive"
        dest = parent / title / path.name
        if platform_from_path(str(dest)) == slug:
            return dest
    dest = root / "imported" / path.name
    if slug and platform_from_path(str(dest)) != slug:
        dest = dest.parent / slug / path.name
    return dest


def _rom_targets(
    files: list[Any],
    root: Path,
    title: str = "",
    expected: str | None = None,
) -> dict[Path, Path]:
    targets: dict[Path, Path] = {}
    resolved = root.resolve()
    if expected and expected not in SUPPORTED_PLATFORMS:
        return targets
    for source in map(Path, files):
        if source.is_symlink() or not source.is_file() or is_non_game_path(str(source)):
            continue
        path = source.resolve()
        if path != source.absolute() or is_non_game_path(str(path)):
            continue
        if expected == "pc":
            # Register in place. Copying an installer without its siblings
            # breaks multi-file packages and needlessly duplicates large files.
            if pc_payload(path):
                targets[path] = path
            continue
        if path.suffix.lower() not in ROM_EXTENSIONS:
            continue
        dest = (
            path
            if path.is_relative_to(resolved)
            else _rom_destination(path, root, title, expected)
        )
        if not emulator_file(str(dest)):
            continue
        if expected and platform_from_path(str(dest)) != expected:
            continue
        targets.setdefault(dest, path)
    return targets


def _store_rom(source: Path, dest: Path, root: Path) -> int | None:
    import filecmp
    import shutil

    if dest.is_symlink() or not dest.resolve().is_relative_to(root.resolve()):
        return None
    if source == dest:
        return source.stat().st_size
    if dest.parent.resolve() != root.resolve() / dest.parent.relative_to(root):
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        output = dest.open("xb")
    except FileExistsError:
        if dest.is_file() and filecmp.cmp(source, dest, shallow=False):
            return dest.stat().st_size
        return None
    try:
        with output, source.open("rb") as stream:
            shutil.copyfileobj(stream, output)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return dest.stat().st_size


# no-intro / TOSEC region + dump tags to strip for a clean display title,
# e.g. "Super Mario World (USA) [!].sfc" -> "Super Mario World".
_ROM_TAG_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def _clean_rom_title(filename: str) -> str:
    """Derive a human title from a ROM filename (strip extension + region tags)."""
    stem = Path(filename).stem
    stem = _ROM_TAG_RE.sub("", stem)
    stem = stem.replace("_", " ").strip()
    return re.sub(r"\s{2,}", " ", stem) or Path(filename).stem


# Common PC game release groups
TRUSTED_GAME_GROUPS = [
    "CODEX",
    "PLAZA",
    "SKIDROW",
    "GOG",
    "RELOADED",
    "HOODLUM",
    "DODI",
    "FITGIRL",
    "KAOS",
    "RUNE",
    "TENOKE",
    "RAZOR1911",
    "PROPHET",
    "CPY",
    "EMPRESS",
    "GOLDBERG",
    "TINYISO",
]

_FORMAT_POINTS = {
    "GOG": 15,
    "REPACK": 13,
    "ISO": 12,
    "NSP": 8,
    "XCI": 8,
    "CIA": 8,
    "PKG": 8,
}

# Game format patterns
_FORMAT_RE = re.compile(
    r"\b(ISO|GOG|Steam|NSP|XCI|CIA|PKG|XBLA|ROM|Repack|Portable)\b",
    re.IGNORECASE,
)


@dataclass
class _GameInventory:
    """Stage rows until the entire package and the installation receipt are valid."""

    additions: list["MediaFile"] = field(default_factory=list)
    platform: str | None = None
    count: int = 0


async def _game_inventory(
    db: Any,
    candidates: dict[Path, Path],
    root: Path,
    expected: str | None,
    context: dict[str, Any],
) -> _GameInventory:
    from streamarr.modules.gaming.services.installs.storage import InstallError
    from streamarr.modules.media.models.media import MediaFile
    from streamarr.modules.playback.services.source_selection import registered_files

    media_item = context["media_item"]
    release = context.get("release")
    inventory = _GameInventory()
    registered = await registered_files(db, candidates)
    for dest, source in candidates.items():
        owners = registered.get(dest, ())
        if any(row.media_item_guid != media_item.guid for row in owners):
            if expected == "pc" and context.get("download"):
                raise InstallError("conflicting_build")
            logger.warning("ROM destination belongs to another title")
            continue
        size: int | None
        if expected == "pc":
            size = (await asyncio.to_thread(source.stat)).st_size
        else:
            size = await asyncio.to_thread(_store_rom, source, dest, root)
        if size is None:
            logger.warning("Skipping conflicting ROM filename")
            continue
        if not owners:
            inventory.additions.append(
                MediaFile(
                    guid=uuid.uuid4(),
                    media_item_guid=media_item.guid,
                    file_path=str(dest),
                    file_name=dest.name,
                    file_size=size,
                    format=PC_PACKAGE if expected == "pc" else dest.suffix.lstrip("."),
                    source_release_guid=release.guid if release else None,
                )
            )
        inventory.platform = inventory.platform or platform_from_path(str(dest))
        inventory.count += 1
    return inventory


class GameLibraryPlugin(LibraryBase):
    """Plugin for managing game libraries."""

    def get_name(self) -> str:
        return "Game Library"

    def get_library_type(self) -> str:
        return "GAMES"

    async def get_default_path(self) -> str:
        return "/library/games"

    async def extract_release_metadata(self, release_title: str) -> dict[str, Any]:
        """Extract game-specific metadata from a release title."""
        metadata: dict[str, Any] = {
            "original_title": release_title,
            "platform": "PC",
            "game_format": None,
            "release_group": None,
            "is_repack": False,
            "is_update": False,
            "is_dlc": False,
        }

        title_upper = release_title.upper()

        if platform := platform_from_release_title(release_title):
            metadata["platform"] = platform_label(platform)

        # Format
        fmt_match = _FORMAT_RE.search(release_title)
        if fmt_match:
            metadata["game_format"] = fmt_match.group(1).upper()

        # Release group (last hyphenated word)
        group_match = re.search(r"-(\w+)$", release_title.rstrip())
        if group_match:
            metadata["release_group"] = group_match.group(1)

        # Flags
        metadata["is_repack"] = bool(re.search(r"\bREPACK\b", title_upper))
        metadata["is_update"] = bool(re.search(r"\bUPDATE\b", title_upper))
        metadata["is_dlc"] = bool(re.search(r"\bDLC\b", title_upper))

        return metadata

    async def score_release(
        self, metadata: dict[str, Any], preferences: dict[str, Any] | None = None
    ) -> float:
        """Score a game release.

        Platform scoring is derived from the RAW release title (not the
        PC-defaulted ``metadata['platform']``) so a native console ROM — which
        streamarr can actually run in the retro container — is preferred over an
        unofficial PC port. An untagged title (typical no-intro ROM name) is
        treated as a likely ROM and ranked above PC.
        """
        from streamarr.modules.gaming.services.game_platforms import (
            is_retro_platform,
        )

        score = 0.0

        # Platform scoring (0-30). Prefer emulatable-here console ROMs.
        rel_platform = platform_from_release_title(
            metadata.get("original_title") or metadata.get("title") or ""
        )
        if is_retro_platform(rel_platform):
            score += 30  # native ROM we can boot in streamarr-retro
        elif rel_platform is None:
            score += 22  # untagged (likely a no-intro ROM) — favour over PC
        elif rel_platform == "pc":
            score += 18  # PC/PC-port — streamable, but not the native ROM
        else:
            score += 8  # modern console we can't emulate here

        # Steam and unknown formats share the default.
        score += _FORMAT_POINTS.get((metadata.get("game_format") or "").upper(), 10)

        # Release group trust (0-10)
        group = (metadata.get("release_group") or "").upper()
        if group in TRUSTED_GAME_GROUPS:
            score += 10
        elif group:
            score += 5

        # Penalties
        if metadata.get("is_update"):
            score -= 15  # Updates alone aren't useful
        if metadata.get("is_dlc"):
            score -= 10  # DLC alone not useful

        # Repack bonus (smaller download)
        if metadata.get("is_repack"):
            score += 5

        # Release age scoring
        age_score = self.score_release_age(metadata, preferences)
        if age_score <= -1000:
            return 0.0
        score += age_score

        return min(100.0, max(0.0, score))

    async def get_library_stats(self, path: str) -> dict[str, Any]:
        return await asyncio.to_thread(library_file_stats, path, _GAME_EXTENSIONS)

    async def get_supported_extensions(self) -> list[str]:
        """Retro ROM extensions this library ingests."""
        return sorted(ROM_EXTENSIONS)

    async def extract_metadata_from_filename(self, filename: str) -> dict[str, Any]:
        """Parse a clean title (+ platform hint) from a ROM filename."""
        return {
            "title": _clean_rom_title(filename),
            "platform": platform_from_path(filename)
            or platform_from_release_title(filename),
        }

    async def extract_metadata_from_path(self, path: str) -> dict[str, Any]:
        """Parse title + canonical platform from a ROM's full path.

        Preferred over :meth:`extract_metadata_from_filename` during a scan: ROM
        collections are laid out one directory per system, which is the only way
        to tell the systems that share an extension apart (an ``.bin`` under
        ``atari2600/`` is not a Mega Drive ROM).
        """
        game = Path(path)
        title = game.parent.name if is_xbox_manifest(game.name) else game.name
        return {
            "title": _clean_rom_title(title),
            "platform": platform_from_path(path),
        }

    async def scan_library(self, path: str) -> list[dict[str, Any]]:
        """Scan the games library path for retro ROM files.

        Returns one dict per ROM (same shape as the movie scanner —
        ``path``/``filename``/``size``/``extension`` plus a parsed ``title``
        and ``platform``). Persistence into MediaItem/MediaFile happens in
        ``LibraryService.scan_library_for_media`` (games are ingested, not just
        discovered).

        BIOS/firmware images are skipped: ROM sets ship them alongside the ROMs
        with the same extensions (``roms/bios/psx/scph1001.bin``), and they are
        not playable titles — ingesting them filled the library with entries
        like "scph1001".
        """
        discovered = await asyncio.to_thread(self._scan_rom_files, path)
        # A regional name may differ completely from the main title. Only
        # trust our system/title layout if a matching original is present.
        anchors = set()
        for info in discovered:
            info.update(await self.extract_metadata_from_path(info["path"]))
            folder = Path(info["path"]).parent
            system = info["platform"]
            if (
                system in _CARTRIDGES
                and folder.parent.parent.name == "roms"
                and platform_folder(folder.parent.name) == system
                and info["title"] == folder.name
                and not _PART.search(info["filename"])
            ):
                anchors.add((folder, system))
        for info in discovered:
            folder = Path(info["path"]).parent
            if (folder, info["platform"]) in anchors and not _PART.search(
                info["filename"]
            ):
                info["title"] = folder.name
        return discovered

    @staticmethod
    def _scan_rom_files(path: str) -> list[dict[str, Any]]:
        discovered: list[dict[str, Any]] = []
        skipped_support_files = 0
        try:
            path_obj = Path(path)
            if not path_obj.exists():
                logger.warning("Game library path does not exist: %s", path)
                return discovered

            for file_path in path_obj.rglob("*"):
                if file_path.is_symlink() or not file_path.is_file():
                    continue
                if not emulator_file(file_path.as_posix()):
                    skipped_support_files += 1
                    continue
                file_info: dict[str, Any] = {
                    "path": str(file_path),
                    "filename": file_path.name,
                    "size": file_path.stat().st_size,
                    "extension": file_path.suffix.lower(),
                }
                discovered.append(file_info)

            logger.info(
                "Found %s ROM files in %s (skipped %s support files)",
                len(discovered),
                path,
                skipped_support_files,
            )

        except Exception as e:
            logger.error("Error scanning game library %s: %s", path, e)

        return discovered

    @staticmethod
    def stamp_retro_profile(media_item: Any, platform: str | None = None) -> None:
        """Ensure the item launches via the retro container profile.

        Merges ``extra_data.coordinator.profile = "retro"`` (and an optional
        ``platform`` hint) WITHOUT clobbering any other ``extra_data`` /
        ``coordinator`` keys. The launch resolver keys off this to pick the retro
        profile and auto-derive the ROM bind mount from the game's MediaFile.
        A fresh dict is assigned so SQLAlchemy tracks the JSON change.
        """
        raw = media_item.extra_data
        data = dict(raw) if isinstance(raw, dict) else {}
        raw_config = data.get("coordinator")
        coordinator = dict(raw_config) if isinstance(raw_config, dict) else {}
        coordinator.setdefault("profile", profile_for_platform(platform) or "retro")
        data["coordinator"] = coordinator
        if platform:
            data.setdefault("platform", platform)
        media_item.extra_data = data

    async def handle_completed_download(
        self,
        *,
        download_context: dict[str, Any],
        files: list[Any],
        db: Any,
    ) -> dict[str, Any]:
        """Copy ROMs into the library and register PC packages with their companions in place."""
        from streamarr.modules.gaming.services.game_releases import (
            catalog_platforms,
            release_platform,
        )
        from streamarr.modules.gaming.services.installs.queue import receive
        from streamarr.modules.gaming.services.installs.storage import InstallError
        from streamarr.modules.libraries.services.library_scanner import lock_game_files
        from streamarr.modules.media.models.media import AvailabilityStatus

        media_item = download_context["media_item"]
        release = download_context.get("release")
        expected = (
            release_platform(release.title, getattr(release, "release_metadata", None))
            if release
            else None
        )
        if release and not expected:
            platforms = await catalog_platforms(db, media_item.guid)
            if len(platforms) == 1:
                expected = next(iter(platforms))
        root = Path(await self.get_default_path())
        await lock_game_files(db)
        candidates = await asyncio.to_thread(
            _rom_targets, files, root, media_item.title, expected
        )
        installation = None
        try:
            inventory = await _game_inventory(
                db, candidates, root, expected, download_context
            )
            if not inventory.count:
                logger.error(
                    "Game %s: no matching files in completed download", media_item.title
                )
                return {
                    "success": False,
                    "error": "No matching game files in completed download",
                }
            if expected == "pc" and (download := download_context.get("download")):
                package = await receive(db, media_item, download, release)
                installation = str(package.guid)
            elif expected != "pc":
                self.stamp_retro_profile(media_item, inventory.platform)
        except InstallError as exc:
            return {"pc_package": True, "success": False, "error": str(exc)}
        for row in inventory.additions:
            db.add(row)
        media_item.availability_status = AvailabilityStatus.AVAILABLE
        # The download service commits the verified inventory, file rows and
        # completion acknowledgement in a single transaction.
        if not installation:
            await db.commit()

        return {
            "pc_package": expected == "pc",
            **({"installation": installation} if installation else {}),
            "success": True,
            "files_imported": inventory.count,
            "game_title": media_item.title,
        }

    def get_settings_schema(self) -> dict[str, Any]:
        return {
            "enable_library": {"default": True, "key": "enabled"},
            "library_path": {"default": "/library/games"},
        }
