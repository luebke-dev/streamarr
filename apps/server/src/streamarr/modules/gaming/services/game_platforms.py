"""Game platforms shared by discovery, release matching and the launch resolver."""

import os
import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PlatformSpec:
    label: str
    core: str | None
    extensions: str
    aliases: tuple[str, ...] = ()
    # Enable the matching built-in runner and platform to offer standalone targets.
    standalone: str | None = None
    experimental: bool = False


_PLATFORMS = {
    "nes": PlatformSpec(
        "NES",
        "nestopia",
        "nes fds unf unif",
        ("nintendo entertainment system", "famicom", "fc"),
    ),
    "snes": PlatformSpec(
        "Super Nintendo",
        "snes9x",
        "sfc smc swc fig bs",
        ("super nintendo entertainment system", "super famicom", "sfc"),
    ),
    "n64": PlatformSpec(
        "Nintendo 64",
        "mupen64plus_next",
        "n64 z64 v64 ndd",
        ("64dd", "nintendo 64dd", "nintendo64"),
    ),
    "gamecube": PlatformSpec(
        "GameCube",
        "dolphin",
        "gcm tgc rvz gcz wia ciso iso dol",
        ("nintendo gamecube", "game cube", "ngc", "gcn"),
    ),
    "wii": PlatformSpec(
        "Wii", "dolphin", "wbfs wad rvz gcz wia ciso iso dol", ("nintendo wii",)
    ),
    "wiiu": PlatformSpec(
        "Wii U", "cemu", "wua wud wux rpx iso", ("nintendo wii u", "nintendo wiiu")
    ),
    "switch": PlatformSpec(
        "Nintendo Switch",
        None,
        "nro nsp xci",
        ("nsw", "switch 1", "nintendo switch 1"),
        standalone="Ryubing",
        experimental=True,
    ),
    "switch2": PlatformSpec(
        "Nintendo Switch 2",
        None,
        "nro",
        ("switch 2", "nsw2", "nintendo switch2"),
        standalone="NeXo2",
        experimental=True,
    ),
    "gamewatch": PlatformSpec(
        "Game & Watch", "gw", "mgw", ("game and watch", "game watch")
    ),
    "gb": PlatformSpec("Game Boy", "gambatte", "gb dmg", ("gameboy",)),
    "gbc": PlatformSpec("Game Boy Color", "gambatte", "gbc", ("gameboy color",)),
    "gba": PlatformSpec("Game Boy Advance", "mgba", "gba", ("gameboy advance",)),
    "ds": PlatformSpec("Nintendo DS", "melondsds", "nds", ("nds",)),
    "dsi": PlatformSpec("Nintendo DSi", "melondsds", "ids dsi nds", ("ndsi",)),
    "3ds": PlatformSpec(
        "Nintendo 3DS",
        "azahar",
        "3ds 3dsx cci cxi z3dsx zcci zcxi",
        ("n3ds", "new nintendo 3ds"),
    ),
    "pokemini": PlatformSpec("Pokémon Mini", "pokemini", "min", ("pokemon mini",)),
    "virtualboy": PlatformSpec(
        "Virtual Boy", "mednafen_vb", "vb vboy", ("nintendo virtual boy",)
    ),
    "psx": PlatformSpec(
        "PlayStation",
        "pcsx_rearmed",
        "bin cue chd iso img pbp m3u ccd",
        ("sony playstation", "ps1", "ps one", "psone", "playstation 1"),
    ),
    "ps2": PlatformSpec(
        "PlayStation 2",
        "pcsx2",
        "iso cso zso cue chd ciso m3u",
        ("playstation2", "ps 2"),
    ),
    "ps3": PlatformSpec(
        "PlayStation 3",
        "rpcs3",
        "self pkg iso",
        ("playstation3", "ps 3"),
        experimental=True,
    ),
    "ps4": PlatformSpec(
        "PlayStation 4", "shadps4", "pkg", ("playstation4", "ps 4"), experimental=True
    ),
    "ps5": PlatformSpec(
        "PlayStation 5",
        None,
        "elf zar",
        ("playstation5", "ps 5"),
        standalone="KytyPS5",
        experimental=True,
    ),
    "psp": PlatformSpec(
        "PlayStation Portable", "ppsspp", "cso pbp iso chd", ("sony psp",)
    ),
    "vita": PlatformSpec(
        "PlayStation Vita",
        "vita3k",
        "vpk pkg zip",
        ("ps vita", "psvita"),
        experimental=True,
    ),
    "xbox": PlatformSpec("Xbox", "xemu", "xiso iso chd", ("original xbox", "xb0x")),
    "xbox360": PlatformSpec(
        "Xbox 360",
        "xenia_edge",
        "xex xcp zar iso m3u",
        ("x360", "xb360"),
        experimental=True,
    ),
    "xboxone": PlatformSpec(
        "Xbox One",
        None,
        "",
        ("xbox one x", "xbox one s", "xb1", "xbone"),
        standalone="XValkyrie",
        experimental=True,
    ),
    "xboxseries": PlatformSpec(
        "Xbox Series X|S",
        None,
        "",
        ("xbox series", "xboxseriesx", "xboxseriess", "xsx", "xss"),
        standalone="XValkyrie",
        experimental=True,
    ),
    "genesis": PlatformSpec(
        "Sega Genesis",
        "genesis_plus_gx",
        "md gen smd sgd 68k bin",
        (
            "sega mega drive/genesis",
            "sega mega drive",
            "mega drive",
            "megadrive",
            "md",
            "smd",
        ),
    ),
    "mastersystem": PlatformSpec(
        "Master System", "genesis_plus_gx", "sms", ("sega master system", "sms")
    ),
    "sg1000": PlatformSpec("Sega SG-1000", "gearsystem", "sg", ("sg 1000",)),
    "gamegear": PlatformSpec(
        "Game Gear", "genesis_plus_gx", "gg", ("sega game gear", "gg")
    ),
    "megacd": PlatformSpec(
        "Sega Mega-CD",
        "genesis_plus_gx",
        "cue chd iso m3u",
        ("sega cd", "mega cd", "scd"),
    ),
    "sega32x": PlatformSpec("Sega 32X", "picodrive", "32x", ("32x",)),
    "saturn": PlatformSpec("Sega Saturn", "mednafen_saturn", "cue chd ccd toc m3u"),
    "dreamcast": PlatformSpec(
        "Dreamcast", "flycast", "gdi cdi chd cue m3u", ("sega dreamcast", "dc")
    ),
    "atari2600": PlatformSpec(
        "Atari 2600", "stella", "a26 bin", ("2600", "vcs", "atari vcs", "a2600")
    ),
    "atari5200": PlatformSpec("Atari 5200", "atari800", "a52 bin", ("5200", "a52")),
    "atari7800": PlatformSpec("Atari 7800", "prosystem", "a78 bin", ("7800", "a78")),
    "jaguar": PlatformSpec("Atari Jaguar", "virtualjaguar", "jag j64 bin", ("jag",)),
    "lynx": PlatformSpec("Atari Lynx", "handy", "lnx lyx", ("lnx",)),
    "pcengine": PlatformSpec(
        "PC Engine",
        "mednafen_pce_fast",
        "pce",
        ("turbografx 16", "turbografx", "tg16", "turbografx 16/pc engine", "pce"),
    ),
    "pcenginecd": PlatformSpec(
        "PC Engine CD", "mednafen_pce_fast", "chd cue ccd", ("turbografx cd", "pce cd")
    ),
    "supergrafx": PlatformSpec(
        "SuperGrafx", "mednafen_supergrafx", "sgx pce", ("pc engine supergrafx",)
    ),
    "pcfx": PlatformSpec("PC-FX", "mednafen_pcfx", "cue chd ccd"),
    "arcade": PlatformSpec(
        "Arcade", "fbneo", "zip 7z chd", ("mame", "neo geo", "neogeo", "fbneo", "fba")
    ),
    "neocd": PlatformSpec("Neo Geo CD", "neocd", "cue chd", ("neogeo cd",)),
    "ngp": PlatformSpec("Neo Geo Pocket", "mednafen_ngp", "ngp"),
    "ngpc": PlatformSpec("Neo Geo Pocket Color", "mednafen_ngp", "ngc ngpc npc"),
    "3do": PlatformSpec(
        "3DO",
        "opera",
        "iso bin chd cue",
        ("3do interactive multiplayer", "panasonic 3do"),
    ),
    "colecovision": PlatformSpec(
        "ColecoVision", "gearcoleco", "col cv bin", ("coleco vision", "coleco", "col")
    ),
    "wonderswan": PlatformSpec(
        "WonderSwan", "mednafen_wswan", "ws", ("bandai wonderswan",)
    ),
    "wonderswancolor": PlatformSpec(
        "WonderSwan Color", "mednafen_wswan", "wsc", ("bandai wonderswan color",)
    ),
    "channel_f": PlatformSpec(
        "Fairchild Channel F", "freechaf", "chf bin", ("channel f",)
    ),
    "intellivision": PlatformSpec(
        "Intellivision", "freeintv", "int bin", ("mattel intellivision",)
    ),
    "odyssey2": PlatformSpec(
        "Magnavox Odyssey²", "o2em", "bin", ("odyssey 2", "videopac g7000")
    ),
    "vectrex": PlatformSpec("Vectrex", "vecx", "vec bin"),
    "supervision": PlatformSpec("Watara Supervision", "potator", "sv"),
    "arduboy": PlatformSpec("Arduboy", "ardens", "arduboy"),
    "pc": PlatformSpec(
        "PC",
        None,
        "exe msi",
        (
            "pc (microsoft windows)",
            "microsoft windows",
            "windows",
            "win",
            "linux",
            "mac",
            "macos",
            "dos",
        ),
    ),
}


def _norm(text: str) -> str:
    return re.sub(r"[\s._-]+", " ", str(text).lower()).strip()


# Match complete model names before the family name. Prefixing every Sony
# model prevents "Sony PlayStation 4" from being indexed as a PlayStation.
def _aliases() -> dict[str, str]:
    aliases = {}
    for slug, spec in _PLATFORMS.items():
        for name in (slug, spec.label, *spec.aliases):
            key = _norm(name)
            aliases[key] = slug
            if key.startswith("playstation"):
                aliases["sony " + key] = slug
    return aliases


_ALIAS_TO_SLUG = _aliases()
# Do not match generic two-letter words, file extensions or bare years as tags
# inside release titles. They are still valid explicit names and folder names.
_TAGS = sorted(
    (
        k
        for k in _ALIAS_TO_SLUG
        if k
        not in {
            "win",
            "fc",
            "md",
            "dc",
            "mac",
            "col",
            "2600",
            "5200",
            "7800",
        }
    ),
    key=len,
    reverse=True,
)
_TAG_RE = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, _TAGS)) + r")(?!\w)")
GIGABYTE_SIZE = re.compile(r"\b(?:from[. _-]+\d+|\d+[.,]\d+)[. _-]*gb\b", re.IGNORECASE)
_PC_PORT_RE = re.compile(r"\bpc[-_. ]?port\b", re.IGNORECASE)


def normalize_platform(name: str | None) -> str | None:
    if not name:
        return None
    normalized = _norm(name)
    if slug := _ALIAS_TO_SLUG.get(normalized):
        return slug
    match = _TAG_RE.search(normalized)
    return _ALIAS_TO_SLUG[match[0]] if match else None


def normalize_platforms(names) -> set[str]:
    return {slug for name in names or () if (slug := normalize_platform(name))}


def platform_from_release_title(title: str | None) -> str | None:
    if not title:
        return None
    # Repack sizes such as "(From.15.5.GB)" are not Game Boy tags.
    title = GIGABYTE_SIZE.sub(" ", title)
    return "pc" if _PC_PORT_RE.search(title) else normalize_platform(title)


def platform_spec(slug: str | None) -> PlatformSpec | None:
    return _PLATFORMS.get(slug or "")


def platform_label(slug: str | None) -> str:
    spec = platform_spec(slug)
    return spec.label if spec else (slug or "").upper()


def retro_core_for(slug: str | None) -> str | None:
    spec = platform_spec(slug)
    return spec.core if spec else None


def is_retro_platform(slug: str | None) -> bool:
    return retro_core_for(slug) is not None


def profile_for_platform(slug: str | None) -> str | None:
    """Standalone profiles are named after the platform and explicitly configured."""
    if is_retro_platform(slug):
        return "retro"
    if slug == "pc":
        return "wine"
    return slug if slug in STANDALONE_PROFILES else None


STANDALONE_PROFILES = frozenset(
    slug for slug, spec in _PLATFORMS.items() if spec.standalone
)
# Discovery covers every supported target, independently of the installed ROMs.
SUPPORTED_PLATFORMS = frozenset(
    slug for slug in _PLATFORMS if profile_for_platform(slug)
)
_EMULATOR_EXTENSIONS = {
    slug: frozenset("." + ext for ext in spec.extensions.split())
    for slug, spec in _PLATFORMS.items()
    if slug != "pc"
}
ROM_EXTENSIONS: frozenset[str] = frozenset().union(*_EMULATOR_EXTENSIONS.values())
_FILE_PLATFORMS = {
    ext: {slug for slug, exts in _EMULATOR_EXTENSIONS.items() if ext in exts}
    for ext in ROM_EXTENSIONS
}
# Preserve legacy single-disc defaults. ISO, PKG, ZAR and other shared
# formats without a safe default need explicit directory or title context.
_DEFAULTS = {
    ".bin": "genesis",
    ".chd": "psx",
    ".cue": "psx",
    ".m3u": "psx",
    ".pbp": "psx",
    ".ccd": "psx",
    ".zip": "arcade",
    ".nds": "ds",
    ".pce": "pcengine",
    ".nro": "switch",
    ".exe": "pc",
    ".msi": "pc",
}
_NON_GAME_DIRS = {
    "bios",
    "bioses",
    "bios files",
    "firmware",
    "system",
    "system files",
    "keys",
}
# Keep PC packages with their multi-file installer. They must never be treated
# as a launchable arcade ZIP or disc image based on the suffix alone.
PC_PACKAGE = "pc-package"
PC_PACKAGE_EXTENSIONS = frozenset({".exe", ".msi", ".iso", ".rar", ".7z", ".zip"})


def pc_payload(path) -> bool:
    """Include split archives and Linux executables without an extension."""
    if path.suffix.lower() in PC_PACKAGE_EXTENSIONS or path.name.lower().endswith(
        ".7z.001"
    ):
        return True
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as stream:
            return stream.read(4) == b"\x7fELF"
    except OSError:
        return False


PC_SUPPORT_FILE = re.compile(r"(^|/)pc/(.*/)?(fg-[^/]+|index)[.]bin$")


def is_non_game_path(path: str | None) -> bool:
    """Exclude firmware even when it shares a game extension."""
    dirs = str(path or "").replace("\\", "/").lower().split("/")[:-1]
    return bool(set(dirs) & _NON_GAME_DIRS)


def platform_from_extension(path: str | None) -> str | None:
    if not path:
        return None
    ext = os.path.splitext(path)[1].lower()
    candidates = _FILE_PLATFORMS.get(ext, set())
    return next(iter(candidates)) if len(candidates) == 1 else _DEFAULTS.get(ext)


def is_xbox_manifest(path: str) -> bool:
    return os.path.basename(path).lower() == "appxmanifest.xml"


def platform_folder(folder: str) -> str | None:
    """Only whole folder names count as system directories."""
    return _ALIAS_TO_SLUG.get(_norm(folder))


def _folder_platform(parts: list[str]) -> str | None:
    for folder in reversed(parts):
        if slug := platform_folder(folder):
            return slug
    return None


def _manifest_platform(parts: list[str]) -> str | None:
    """Only accept a manifest in a title directory immediately below an Xbox root."""
    xbox = {"xboxone", "xboxseries"}
    if len(parts) < 2 or _ALIAS_TO_SLUG.get(_norm(parts[-2])) not in xbox:
        return None
    slug = _folder_platform(parts)
    return slug if slug in xbox else None


def _tagged_platform(parts: list[str], stem: str, candidates: set[str]) -> str | None:
    """Use a system tag only if the file format is supported on that system."""
    for part in (*reversed(parts), stem):
        if (slug := normalize_platform(part)) and slug in candidates:
            return slug
    return None


def platform_from_path(path: str | None, file_format: str | None = None) -> str | None:
    """Use directory context for shared formats, with a filename tag as fallback."""
    if not path or is_non_game_path(path):
        return None
    if file_format == PC_PACKAGE:
        return "pc"
    parts = str(path).replace("\\", "/").split("/")
    filename = parts.pop()
    stem, suffix = os.path.splitext(filename)
    ext = suffix.lower()
    if ext in {".exe", ".msi"}:
        return "pc"
    if is_xbox_manifest(filename):
        return _manifest_platform(parts)
    candidates = _FILE_PLATFORMS.get(ext)
    if not candidates:
        return None
    if len(candidates) == 1 and ext != ".7z":
        return next(iter(candidates))
    if slug := _folder_platform(parts):
        archive = ext in {".7z", ".zip"} and is_retro_platform(slug)
        return slug if archive or slug == "pc" or slug in candidates else None
    if ext == ".iso" and stem.lower().endswith(".xiso"):
        return "xbox"
    return _tagged_platform(parts, stem, candidates) or platform_from_extension(path)


def emulator_file(path: str) -> bool:
    """Only games with an unambiguous platform may be ingested as playable."""
    if PC_SUPPORT_FILE.search(path.lower()):
        return False
    return platform_from_path(path) not in {None, "pc"}


# System ROMs listed by https://docs.libretro.com/library/opera/ .
# A font ROM or a README in the system folder is not a bootable BIOS.
OPERA_BIOS = {
    "panafz1.bin": "f47264dd47fe30f73ab3c010015c155b",
    "panafz10.bin": "51f2f43ae2f3508a14d9f56597e2d3ce",
    "panafz10-norsa.bin": "1477bda80dc33731a65468c1f5bcbee9",
    "panafz10e-anvil.bin": "a48e6746bd7edec0f40cff078f0bb19f",
    "panafz10e-anvil-norsa.bin": "cf11bbb5a16d7af9875cca9de9a15e09",
    "panafz1j.bin": "a496cfdded3da562759be3561317b605",
    "panafz1j-norsa.bin": "f6c71de7470d16abe4f71b1444883dc8",
    "goldstar.bin": "8639fd5e549bd6238cfee79e3e749114",
    "sanyotry.bin": "35fa1a1ebaaeea286dc5cd15487c13ea",
    "3do_arcade_saot.bin": "8970fc987ab89a7f64da9f8a8c4333ff",
}


# Required files relative to the read-only, per-platform system mount. Each
# group contains alternatives. Existing region-specific platforms keep their
# own validation (e.g. the 3DO checksum check in the game audit).
_DOLPHIN = (("dolphin-emu/Sys/codehandler.bin",),)
SYSTEM_FILES = {
    "ps2": (("pcsx2/bios/*.bin",),),
    "3do": (tuple(OPERA_BIOS),),
    "channel_f": (("sl31253.bin",), ("sl31254.bin",), ("sl90025.bin",)),
    "colecovision": (
        (
            "colecovision.rom",
            "coleco.rom",
            "os7.u2",
            "gearcoleco/colecovision.rom",
            "gearcoleco/coleco.rom",
            "gearcoleco/os7.u2",
        ),
    ),
    "ps3": (("PS3UPDAT.PUP",),),
    "vita": (("vita3k/firmware.pup",), ("vita3k/preinst.pup",)),
    "psp": (("PPSSPP/ppge_atlas.zim",),),
    "xbox": (("xemu/mcpx_1.0.bin",), ("xemu/Complex_4627v1.03.bin",)),
    "wii": _DOLPHIN,
    "gamecube": _DOLPHIN,
    "dsi": (
        ("dsi_firmware.bin",),
        ("dsi_bios7.bin",),
        ("dsi_bios9.bin",),
        ("dsi_nand.bin",),
    ),
    "pcenginecd": (("syscard3.pce", "syscard2.pce", "syscard1.pce", "gexpress.pce"),),
    "pcfx": (("pcfx.rom",),),
    "saturn": (("sega_101.bin", "mpr-17933.bin"),),
    "neocd": (("neocd/*.rom", "neocd/*.bin"),),
    "odyssey2": (("o2rom.bin", "c52.bin", "g7400.bin", "jopac.bin"),),
    "intellivision": (("exec.bin",), ("grom.bin",)),
}
# System files not needed for every game must never block ordinary launches.
# Regional firmware and arcade sets depend on the title.
REGIONAL_SYSTEM_FILES = {
    "megacd": ("bios_CD_E.bin", "bios_CD_U.bin", "bios_CD_J.bin"),
    "arcade": ("fbneo/*.zip",),
}
OPTIONAL_SYSTEM_FILES = {
    "psx": (
        "scph5500.bin",
        "scph5501.bin",
        "scph5502.bin",
        "scph1001.bin",
        "psxonpsp660.bin",
        "scph*.bin",
    ),
    "ds": ("firmware.bin", "bios7.bin", "bios9.bin"),
    "dreamcast": ("dc/dc_boot.bin", "dc/naomi.zip", "dc/naomi2.zip"),
    "n64": ("Mupen64plus/IPL.n64",),
    "nes": ("disksys.rom",),
    "snes": ("BS-X.bin", "STBIOS.bin"),
    "gb": ("gb_bios.bin",),
    "gbc": ("gbc_bios.bin",),
    "gba": ("gba_bios.bin",),
    "genesis": ("bios_MD.bin",),
    "mastersystem": ("bios.sms",),
    "gamegear": ("bios.gg",),
    "lynx": ("lynxboot.img",),
    "pokemini": ("bios.min",),
    "atari5200": ("5200.rom",),
    "atari7800": ("7800 BIOS (U).rom",),
    "jaguar": ("jagboot_m.rom", "jagboot.rom"),
    "vita": ("vita3k/font.pup",),
    "xbox": ("xemu/xbox_eeprom.bin",),
}
_OPTIONAL_SYSTEMS = {"wiiu", "ps4", "3ds"}


def requires_bios(slug: str | None) -> bool:
    return slug in SYSTEM_FILES or slug == "megacd"


def bios_dir_for(slug: str | None) -> str | None:
    if (
        slug in SYSTEM_FILES
        or slug in OPTIONAL_SYSTEM_FILES
        or slug in REGIONAL_SYSTEM_FILES
    ):
        return slug
    return slug if slug in _OPTIONAL_SYSTEMS else None


def firmware_requirements(slug: str) -> list[dict]:
    rules = [
        {"requirement": "required", "paths": list(choices)}
        for choices in SYSTEM_FILES.get(slug, ())
    ]
    for files, requirement in (
        (REGIONAL_SYSTEM_FILES, "conditional"),
        (OPTIONAL_SYSTEM_FILES, "optional"),
    ):
        if slug in files:
            rules.append({"requirement": requirement, "paths": list(files[slug])})
    return rules
