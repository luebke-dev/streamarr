"""Public catalogs and private emulator inputs. No ROM or firmware fixtures."""

import runpy
from pathlib import Path

import pytest

from streamarr.integrations.launchers.catalog import image_key
from streamarr.modules.gaming.services import game_platforms as gp
from streamarr.modules.libraries.types.games import GameLibraryPlugin, _rom_targets


@pytest.mark.parametrize(
    ("tag", "slug", "core"),
    [
        ("Sony.PlayStation.2", "ps2", "pcsx2"),
        ("PS3", "ps3", "rpcs3"),
        ("PlayStation_4", "ps4", "shadps4"),
        ("PlayStation 5", "ps5", None),
        ("PSP", "psp", "ppsspp"),
        ("PlayStation Vita", "vita", "vita3k"),
        ("Xbox", "xbox", "xemu"),
        ("Xbox.360", "xbox360", "xenia_edge"),
        ("Xbox One S", "xboxone", None),
        ("Xbox Series X|S", "xboxseries", None),
        ("Xbox.Series.S", "xboxseries", None),
        ("Nintendo_Switch", "switch", None),
        ("Nintendo Switch 2", "switch2", None),
        ("Nintendo DS", "ds", "melondsds"),
        ("Nintendo DSi", "dsi", "melondsds"),
        ("Nintendo.3DS", "3ds", "azahar"),
        ("Wii-U", "wiiu", "cemu"),
        ("Nintendo GameCube", "gamecube", "dolphin"),
        ("Sega.Saturn", "saturn", "mednafen_saturn"),
        ("Dreamcast", "dreamcast", "flycast"),
    ],
)
def test_distinct_release_tags(tag, slug, core):
    assert gp.normalize_platform(tag) == slug
    assert gp.platform_from_release_title(f"Test title [{tag}] (Europe)") == slug
    assert gp.retro_core_for(slug) == core
    assert gp.profile_for_platform(slug) == (slug if core is None else "retro")


def test_catalog_is_covered_by_build_targets():
    repo = Path(__file__).resolve().parents[4]
    runners = repo / "images/runners"
    from streamarr.modules.gaming.services.runner_catalog import runner_manifest

    cores = set(runner_manifest("retro")["cores"].values())
    labels = runpy.run_path(
        str(repo / "apps/server/migrations/versions/console001_seed_console_catalog.py")
    )["_LABELS"]
    for slug, spec in gp._PLATFORMS.items():
        assert spec.label in labels
        assert gp.normalize_platform(spec.label) == slug
        if slug == "pc":
            continue
        if spec.core:
            assert spec.core in cores
        else:
            assert spec.standalone
            runner = image_key(slug)
            recipe = (runners / runner / "Containerfile").read_text()
            assert f'CMD ["{runner}"]' in recipe


@pytest.mark.parametrize(
    ("path", "platform"),
    [
        ("unknown/Game.iso", None),
        ("pc/Game.iso", "pc"),
        ("Game.pkg", None),
        ("ps2/Game.iso", "ps2"),
        ("ps3/Game.pkg", "ps3"),
        ("PS4/Game.pkg", "ps4"),
        ("PS5/Game.zar", "ps5"),
        ("xbox/Game.iso", "xbox"),
        ("Game.xiso.iso", "xbox"),
        ("xbox360/Game.zar", "xbox360"),
        ("Game.xex", "xbox360"),
        ("wii/Game.rvz", "wii"),
        ("gamecube/Game.rvz", "gamecube"),
        ("Switch/Game.nro", "switch"),
        ("switch2/Game.nro", "switch2"),
        ("Nintendo Switch 2/Game.xci", "switch"),
        ("xboxone/title/AppxManifest.xml", "xboxone"),
        ("xboxseries/title/AppxManifest.xml", "xboxseries"),
        ("xboxone/AppxManifest.xml", None),
        ("title/AppxManifest.xml", None),
        ("ps4/metadata.xml", None),
        ("bios/ps2/pcsx2/bios/rom.bin", None),
        ("firmware/PS3UPDAT.PUP", None),
        ("keys/game.bin", None),
    ],
)
def test_shared_formats_are_disambiguated(path, platform):
    assert gp.platform_from_path(f"/library/games/roms/{path}") == platform


def test_scan_and_import_keep_the_correct_system(tmp_path):
    source = tmp_path / "source"
    for name in (
        "ps2/one.iso",
        "ps3/two.pkg",
        "xboxone/App/AppxManifest.xml",
        "xboxone/App/app.exe",
        "xboxone/app.xml",
        "bios/ps2/example.bin",
        "ps4/PS4UPDATE.PUP",
        "unclassified.iso",
    ):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    (source / "linked.nro").symlink_to(source / "ps2/one.iso")
    scan = GameLibraryPlugin._scan_rom_files(str(source))
    assert {row["filename"] for row in scan} == {
        "one.iso",
        "two.pkg",
        "AppxManifest.xml",
    }
    # A standalone manifest alone must never import an executable tree.
    dest = tmp_path / "library"
    assert set(_rom_targets([row["path"] for row in scan], dest)) == {
        dest / "imported/ps2/one.iso",
        dest / "imported/ps3/two.pkg",
    }
