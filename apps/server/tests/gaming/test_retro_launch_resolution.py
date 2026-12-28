"""Retro (libretro) launch resolution: pinned core + BIOS system mount.

Two things the container cannot work out on its own:

* **The core.** ``run.sh`` guesses it from the ROM extension, but ``.bin`` is an
  Atari 2600 ROM *and* a Mega Drive ROM *and* a raw PSX track — guessing booted
  841 Atari games on ``genesis_plus_gx``. Only the backend knows which ROM set a
  file came from, so it must pin ``RETRO_CORE``.
* **The BIOS.** PSX / Mega-CD / 3DO cores refuse to boot without one, and
  RetroArch looks it up by bare filename in its system directory. Nothing ever
  mounted ``/system``, so those systems could not start at all.

Both are locked here end-to-end through ``resolve_launch_config``.
"""

import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.gaming.models.container_profile import ContainerProfile  # noqa: F401
from streamarr.modules.gaming.routes import game_runtimes as runtime_api
from streamarr.modules.gaming.services import container_profiles as cp
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)

RETRO_IMAGE = "ghcr.io/luebke-dev/streamarr-retro:latest"


@pytest_asyncio.fixture
async def retro_profile(db_session: AsyncSession) -> ContainerProfile:
    """The builtin libretro profile, as its migration seeds it."""
    return await cp.create(
        db_session,
        name="retro",
        kind="libretro",
        docker_image=RETRO_IMAGE,
        runtime_profile="gow-app",
        env={"RETRO_ROM": "{app_ref}", "RETRO_SYSTEM_DIR": "/system"},
        is_builtin=True,
        state_scope="game",
    )


async def _game_with_rom(db: AsyncSession, rom_path: str) -> MediaItem:
    """A GAMES item whose single MediaFile lives at ``rom_path``."""
    item = MediaItem(
        guid=uuid.uuid4(),
        title="Test Game",
        media_type=MediaType.GAMES,
        availability_status=AvailabilityStatus.AVAILABLE,
        extra_data={"coordinator": {"profile": "retro"}},
    )
    db.add(item)
    await db.flush()
    db.add(
        MediaFile(
            guid=uuid.uuid4(),
            media_item_guid=item.guid,
            file_path=rom_path,
            file_name=rom_path.rsplit("/", 1)[-1],
        )
    )
    await db.commit()
    await db.refresh(item)
    return item


def _mount_for(cfg: dict, container_dir: str) -> dict | None:
    return next((m for m in cfg["app_mounts"] if m["container"] == container_dir), None)


@pytest.mark.asyncio
async def test_builtin_tracks_the_release_until_an_admin_changes_the_image(
    db_session, retro_profile, monkeypatch
):
    pinned = f"registry.example.org:5000/streamarr-retro:beta@sha256:{'a' * 64}"
    monkeypatch.setenv("STREAMARR_RETRO_IMAGE", pinned)
    game = await _game_with_rom(db_session, "/library/games/roms/nes/Game.nes")
    assert (await cp.resolve_launch_config(db_session, game))["docker_image"] == pinned

    async def save(image):
        body = runtime_api.RuntimeUpdateRequest(docker_image=image)
        return await runtime_api.update_runtime(
            retro_profile.guid, body, db_session, None
        )

    assert (await save(pinned)).docker_image == pinned
    assert retro_profile.docker_image == RETRO_IMAGE
    monkeypatch.setenv("STREAMARR_RETRO_IMAGE", "registry.example.org/retro:next")
    assert cp.effective_image(retro_profile) == "registry.example.org/retro:next"
    custom = "registry.example.org/retro:custom"
    assert (await save(custom)).docker_image == custom
    assert (await cp.resolve_launch_config(db_session, game))["docker_image"] == custom


def test_a_custom_profile_keeps_its_own_image(monkeypatch):
    monkeypatch.setenv("STREAMARR_RETRO_IMAGE", "registry.example.org/retro:beta")
    profile = SimpleNamespace(name="retro", is_builtin=False, docker_image=RETRO_IMAGE)
    assert cp.effective_image(profile) == RETRO_IMAGE


class TestCoreIsPinned:
    """``RETRO_CORE`` must come from the ROM's path, not the container's guess."""

    @pytest.mark.parametrize(
        ("rom_path", "expected_core"),
        [
            # The regression: identical extension, three different cores.
            ("/library/games/roms/atari2600/Moon Patrol.bin", "stella"),
            ("/library/games/roms/megadrive/Sonic.bin", "genesis_plus_gx"),
            ("/library/games/roms/psx/Some Game.bin", "pcsx_rearmed"),
            # Newly registered systems.
            ("/library/games/roms/3do/Strahl.7z", "opera"),
            ("/library/games/roms/megacd/Sonic CD.chd", "genesis_plus_gx"),
            # Game Gear split back out of mastersystem.
            ("/library/games/roms/gamegear/Sonic.gg", "genesis_plus_gx"),
            # Unambiguous extensions keep working.
            ("/library/games/roms/n64/Mario.z64", "mupen64plus_next"),
            ("/library/games/roms/nes/Zelda.nes", "nestopia"),
            ("/library/games/roms/snes/Chrono.sfc", "snes9x"),
        ],
    )
    @pytest.mark.asyncio
    async def test_core_pinned_from_rom_path(
        self,
        db_session: AsyncSession,
        retro_profile,
        rom_path,
        expected_core,
        monkeypatch,
    ):
        # Core routing is independent from the separate system-file check.
        monkeypatch.setattr(cp, "_system_mount", lambda platform: None)
        game = await _game_with_rom(db_session, rom_path)

        cfg = await cp.resolve_launch_config(db_session, game)

        assert cfg["app_env"]["RETRO_CORE"] == expected_core
        assert cfg["docker_image"] == RETRO_IMAGE

    @pytest.mark.asyncio
    async def test_rom_is_mounted_and_referenced(
        self, db_session: AsyncSession, retro_profile
    ):
        game = await _game_with_rom(
            db_session, "/library/games/roms/n64/Super Mario 64.z64"
        )

        cfg = await cp.resolve_launch_config(db_session, game)

        rom_mount = _mount_for(cfg, "/rom")
        assert rom_mount is not None
        assert rom_mount["ro"] is True
        # RETRO_ROM is the profile's {app_ref} filled with the in-container path.
        assert cfg["app_env"]["RETRO_ROM"] == "/rom/Super Mario 64.z64"

    @pytest.mark.asyncio
    async def test_explicit_per_game_env_wins(
        self, db_session: AsyncSession, retro_profile
    ):
        # An admin override must not be clobbered by the derived core.
        game = await _game_with_rom(
            db_session, "/library/games/roms/atari2600/Moon Patrol.bin"
        )
        game.extra_data = {
            "coordinator": {"profile": "retro", "env": {"RETRO_CORE": "stella_custom"}}
        }
        await db_session.commit()

        cfg = await cp.resolve_launch_config(db_session, game)

        assert cfg["app_env"]["RETRO_CORE"] == "stella_custom"


class TestBiosSystemMount:
    """PSX / Mega-CD / 3DO need their BIOS mounted flat at ``/system``."""

    @pytest.mark.asyncio
    async def test_psx_gets_bios_mount(
        self, db_session: AsyncSession, retro_profile, monkeypatch
    ):
        monkeypatch.setattr(cp.os.path, "isdir", lambda _p: True)
        game = await _game_with_rom(db_session, "/library/games/roms/psx/Jet Moto.pbp")

        cfg = await cp.resolve_launch_config(db_session, game)

        system_mount = _mount_for(cfg, "/system")
        assert system_mount is not None
        assert system_mount["ro"] is True
        # Mounted flat: the per-system folder itself, so the core finds
        # "scph1001.bin" directly inside /system.
        assert system_mount["host"].endswith("/roms/bios/psx")

    @pytest.mark.asyncio
    async def test_megacd_gets_bios_mount(
        self, db_session: AsyncSession, retro_profile, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(cp, "GAMES_LIBRARY_CONTAINER", str(tmp_path))
        monkeypatch.setenv("COORDINATOR_GAMES_LIBRARY_HOST", str(tmp_path))
        game = await _game_with_rom(db_session, f"{tmp_path}/roms/megacd/Sonic CD.chd")
        folder = tmp_path / cp.GAMES_BIOS_SUBDIR / "megacd"
        folder.mkdir(parents=True)
        with pytest.raises(cp.EmulatorSetupError):
            await cp.resolve_launch_config(db_session, game)
        (folder / "bios_CD_E.bin").write_bytes(b"test data")

        cfg = await cp.resolve_launch_config(db_session, game)

        assert _mount_for(cfg, "/system")["host"].endswith("/roms/bios/megacd")

    @pytest.mark.parametrize(
        "rom_path",
        [
            "/library/games/roms/n64/Mario.z64",
            "/library/games/roms/nes/Zelda.nes",
            "/library/games/roms/atari2600/Moon Patrol.bin",
            "/library/games/roms/gamegear/Sonic.gg",
        ],
    )
    @pytest.mark.asyncio
    async def test_cartridge_systems_get_no_bios_mount(
        self, db_session: AsyncSession, retro_profile, monkeypatch, rom_path
    ):
        # Standard cartridges boot without a system directory.
        monkeypatch.setattr(cp.os.path, "isdir", lambda _p: False)
        game = await _game_with_rom(db_session, rom_path)

        cfg = await cp.resolve_launch_config(db_session, game)

        assert _mount_for(cfg, "/system") is None

    @pytest.mark.asyncio
    async def test_missing_bios_dir_is_skipped_not_fatal(
        self, db_session: AsyncSession, retro_profile, monkeypatch
    ):
        # A collection without BIOS files still launches (the core then reports
        # the missing BIOS) rather than failing on a non-existent bind source.
        monkeypatch.setattr(cp.os.path, "isdir", lambda _p: False)
        game = await _game_with_rom(db_session, "/library/games/roms/psx/Jet Moto.pbp")

        cfg = await cp.resolve_launch_config(db_session, game)

        assert _mount_for(cfg, "/system") is None
        assert _mount_for(cfg, "/rom") is not None
        assert cfg["app_env"]["RETRO_CORE"] == "pcsx_rearmed"


class TestNonRetroUnaffected:
    @pytest.mark.asyncio
    async def test_steam_game_gets_no_rom_or_bios(self, db_session: AsyncSession):
        await cp.create(
            db_session,
            name="steam",
            kind="steam",
            docker_image="ghcr.io/games-on-whales/steam:edge",
            runtime_profile="gow-app",
            state_scope="user",
        )
        steam_game = SimpleNamespace(
            extra_data={"coordinator": {"profile": "steam", "app_ref": "440"}}
        )

        cfg = await cp.resolve_launch_config(db_session, steam_game)

        assert cfg["app_mounts"] == []
        assert "RETRO_CORE" not in cfg["app_env"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("slug", "file"),
    [
        ("switch", "File.nro"),
        ("switch2", "Homebrew.nro"),
        ("xboxone", "Title/AppxManifest.xml"),
        ("xboxseries", "Title/AppxManifest.xml"),
        ("ps5", "Example.elf"),
    ],
)
async def test_standalone_is_an_explicit_published_runner(db_session, slug, file):
    game = await _game_with_rom(db_session, f"/library/games/roms/{slug}/{file}")
    game.extra_data = {"coordinator": {"profile": slug}}
    assert not await cp.available_platforms(db_session, game)
    with pytest.raises(cp.EmulatorSetupError, match="Configure"):
        await cp.resolve_launch_config(db_session, game)
    from streamarr.integrations.launchers.catalog import runner_image

    runner = await cp.create(
        db_session,
        name=slug,
        kind="emulator",
        is_builtin=True,
        docker_image=runner_image(slug),
    )
    assert runtime_api._serialize(runner).manifest["platforms"] == [slug]
    await cp.update(db_session, runner, enabled=False)
    assert not await cp.available_platforms(db_session, game)
    with pytest.raises(cp.EmulatorSetupError, match="disabled"):
        await cp.resolve_launch_config(db_session, game, slug)
    await cp.update(db_session, runner, enabled=True)
    [option] = await cp.available_platforms(db_session, game)
    assert (
        option["experimental"] and option["downloaded"] and option["platform"] == slug
    )
    cfg = await cp.resolve_launch_config(db_session, game, slug)
    assert cfg["docker_image"] == runner_image(slug)
    assert cfg["app_env"] == {"STREAMARR_GAME_FILE": "/rom/" + file.split("/")[-1]}
    assert cfg["state_scope"] == "game"
    assert len(cfg["app_mounts"]) == 1
    assert _mount_for(cfg, "/rom")["ro"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("retro_profile")
async def test_no_implicit_cross_platform_fallback(db_session):
    game = await _game_with_rom(db_session, "/library/games/roms/nes/test.nes")
    cfg = await cp.resolve_launch_config(db_session, game, "snes")
    assert not cfg["app_env"].get("RETRO_ROM")
    assert not cfg["app_mounts"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("retro_profile")
async def test_system_mount_rejects_missing_or_linked_files(
    db_session, monkeypatch, tmp_path
):
    monkeypatch.setattr(cp, "GAMES_LIBRARY_CONTAINER", str(tmp_path))
    monkeypatch.setenv("COORDINATOR_GAMES_LIBRARY_HOST", str(tmp_path))
    game = await _game_with_rom(db_session, f"{tmp_path}/roms/ps2/Example.iso")
    folder = tmp_path / cp.GAMES_BIOS_SUBDIR / "ps2" / "pcsx2" / "bios"
    folder.mkdir(parents=True)
    with pytest.raises(cp.EmulatorSetupError, match="PlayStation 2"):
        await cp.resolve_launch_config(db_session, game)
    (tmp_path / "sample").write_text("only test data")
    (folder / "test.bin").symlink_to(tmp_path / "sample")
    with pytest.raises(cp.EmulatorSetupError, match="PlayStation 2"):
        await cp.resolve_launch_config(db_session, game)
    (folder / "regular.bin").write_text("only test data")
    cfg = await cp.resolve_launch_config(db_session, game)
    assert cfg["app_env"]["RETRO_CORE"] == "pcsx2"
    assert _mount_for(cfg, "/system") == {
        "host": str(folder.parent.parent),
        "container": "/system",
        "ro": True,
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("retro_profile")
async def test_rom_choice_uses_same_file_on_next_launch_but_only_for_its_account(
    db_session, test_user, test_user2, tmp_path, monkeypatch
):
    from streamarr.modules.gaming.routes import coordinator as api

    monkeypatch.setattr(cp, "GAMES_LIBRARY_CONTAINER", str(tmp_path))
    folder = tmp_path / "snes" / "Example"
    folder.mkdir(parents=True)
    first, other = folder / "Example (Europe).sfc", folder / "Alt (Japan).sfc"
    first.write_bytes(b"fixture")
    other.write_bytes(b"fixture")
    parent = await _game_with_rom(db_session, str(first))
    alt = await _game_with_rom(db_session, str(other))
    alt.parent_guid = parent.guid
    test_user.gaming_preferences = {"keyboard_layout": "de"}
    await db_session.commit()
    permissions = SimpleNamespace(allowed_libraries=["games"], max_game_streams=1)
    options = await api.coordinator_platforms(
        parent.guid, db_session, test_user, permissions
    )
    files = options[0].roms
    assert {v.name for v in files} == {first.name, other.name}
    assert str(tmp_path) not in options[0].model_dump_json()
    chosen = next(r for r in files if r.name == other.name)
    await api.set_game_rom(
        parent.guid,
        api.RomSelection(file_guid=chosen.file_guid),
        db_session,
        test_user,
        permissions,
    )
    assert test_user.gaming_preferences["keyboard_layout"] == "de"
    options = await api.coordinator_platforms(
        parent.guid, db_session, test_user, permissions
    )
    assert [r.file_guid for r in options[0].roms if r.selected] == [chosen.file_guid]
    for user, filename in ((test_user, other.name), (test_user2, first.name)):
        _, _, config, _ = await api._launch_target(
            db_session, parent.guid, api.LaunchRequest(), user, permissions
        )
        assert config["app_env"]["RETRO_ROM"] == "/rom/" + filename
        if user == test_user:
            assert config["save_game_guid"] == alt.guid
    other.unlink()
    with pytest.raises(api.HTTPException) as unavailable:
        await api._launch_target(
            db_session, parent.guid, api.LaunchRequest(), test_user, permissions
        )
    assert unavailable.value.status_code == 422


@pytest.mark.asyncio
async def test_rom_choice_filters_unrelated_files_and_parental_controls(
    db_session, test_user
):
    from streamarr.modules.gaming.routes import coordinator as api

    game = await _game_with_rom(db_session, "/library/games/roms/nes/Family (US).nes")
    mature = await _game_with_rom(db_session, "/library/games/roms/nes/Other.nes")
    another = await _game_with_rom(db_session, "/library/games/roms/nes/Unrelated.nes")
    game.min_age = another.min_age = 6
    mature.min_age = 18
    mature.parent_guid = game.guid
    test_user.parental_max_age = 12
    await db_session.commit()
    permissions = SimpleNamespace(allowed_libraries=["games"], max_game_streams=1)
    options = await api.coordinator_platforms(
        game.guid, db_session, test_user, permissions
    )
    assert [r.name for r in options[0].roms] == ["Family (US).nes"]
    for forbidden in (mature, another):
        await db_session.refresh(forbidden, ["files"])
        with pytest.raises(api.HTTPException) as rejected:
            await api.set_game_rom(
                game.guid,
                api.RomSelection(file_guid=forbidden.files[0].guid),
                db_session,
                test_user,
                permissions,
            )
        assert rejected.value.status_code == 404
    assert not test_user.gaming_preferences


@pytest.mark.asyncio
@pytest.mark.usefixtures("retro_profile")
@pytest.mark.parametrize(
    ("platform", "rom", "core", "native"),
    [
        ("ps3", "game.iso", "rpcs3", "system/rpcs3/dev_hdd0/home/{user_id}/savedata"),
        ("ps4", "game.pkg", "shadps4", "system/shadPS4/home/{user_id}/savedata"),
        ("n64", "game.z64", "mupen64plus_next", None),
    ],
)
async def test_profile_saves_only_selected_console(
    db_session, monkeypatch, tmp_path, platform, rom, core, native
):
    monkeypatch.setattr(cp, "GAMES_LIBRARY_CONTAINER", str(tmp_path))
    monkeypatch.setenv("COORDINATOR_GAMES_LIBRARY_HOST", str(tmp_path))
    game = await _game_with_rom(db_session, f"{tmp_path}/roms/{platform}/{rom}")
    if platform == "ps3":
        with pytest.raises(cp.EmulatorSetupError, match="PlayStation 3"):
            await cp.resolve_launch_config(db_session, game)
        bios = tmp_path / cp.GAMES_BIOS_SUBDIR / platform
        bios.mkdir(parents=True)
        (bios / "PS3UPDAT.PUP").write_bytes(b"fixture")
    cfg = await cp.resolve_launch_config(db_session, game)
    assert cfg["state_scope"] == "game"
    assert cfg["app_env"]["RETRO_CORE"] == core
    assert all(mount["ro"] for mount in cfg["app_mounts"])
    assert cfg["save_storage"]["folders"] == [
        "saves",
        "states",
        *([native] if native else []),
    ]


def test_private_retro_system_cannot_use_a_shared_home():
    profile = SimpleNamespace(
        is_builtin=True,
        docker_image=RETRO_IMAGE,
        name="retro",
        kind="libretro",
        launcher=None,
        state_scope="user",
    )
    with pytest.raises(cp.EmulatorSetupError, match="per-game"):
        cp._runner_storage(profile, profile, "ps3", None)


@pytest.mark.asyncio
@pytest.mark.usefixtures("retro_profile")
async def test_locked_preferred_system_falls_back_without_forgetting_saved_rom(
    db_session, test_user, tmp_path, monkeypatch
):
    from streamarr.modules.gaming.routes import coordinator as api
    from streamarr.modules.gaming.services.roms import preferred_id

    monkeypatch.setattr(cp, "GAMES_LIBRARY_CONTAINER", str(tmp_path))
    first = tmp_path / "n64" / "A.z64"
    second = tmp_path / "snes" / "B.sfc"
    for rom in (first, second):
        rom.parent.mkdir()
        rom.write_bytes(b"fixture")
    game = await _game_with_rom(db_session, str(first))
    db_session.add(
        MediaFile(
            guid=uuid.uuid4(),
            media_item_guid=game.guid,
            file_path=str(second),
            file_name=second.name,
        )
    )
    await db_session.commit()
    p = SimpleNamespace(
        allowed_libraries=["games"], max_game_streams=1, game_platforms=None
    )
    options = await api.coordinator_platforms(game.guid, db_session, test_user, p)
    preferred = next(
        r for platform in options for r in platform.roms if r.name == first.name
    )
    selection = api.RomSelection(file_guid=preferred.file_guid)
    await api.set_game_rom(game.guid, selection, db_session, test_user, p)
    p.game_platforms = {"snes": "Super Nintendo"}
    assert [
        x.platform
        for x in await api.coordinator_platforms(game.guid, db_session, test_user, p)
    ] == ["snes"]
    with pytest.raises(api.HTTPException):
        await api.set_game_rom(game.guid, selection, db_session, test_user, p)
    with pytest.raises(api.HTTPException) as denied:
        await api._launch_target(
            db_session, game.guid, api.LaunchRequest(platform="n64"), test_user, p
        )
    assert denied.value.status_code == 403
    _, _, selected, _ = await api._launch_target(
        db_session, game.guid, api.LaunchRequest(), test_user, p
    )
    assert selected["platform"] == "snes"
    assert selected["app_env"]["RETRO_ROM"] == "/rom/B.sfc"
    assert preferred_id(test_user, game.guid) == str(preferred.file_guid)
    p.game_platforms = None
    _, _, selected, _ = await api._launch_target(
        db_session, game.guid, api.LaunchRequest(), test_user, p
    )
    assert selected["platform"] == "n64"
