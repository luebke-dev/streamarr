---
description: Set up Coordinator game runtimes, assign a launcher and saved state, configure WebRTC and session limits, and check RetroArch systems and firmware.
---

# Game streaming

Coordinator runs games for the [Android, desktop and browser players](../user-guide/games.md). Streamarr manages access, library entries and launch profiles. A game needs a working executable, launcher or supported ROM before it can stream.

## Prepare the host

1. Compose starts Coordinator automatically. For Docker sessions on a trusted host, [grant host access](../getting-started/installation.md#game-containers). On Kubernetes configure the [experimental Helm runtime](advanced/helm.md#workload-placement). A reachable API can accept settings before the host is ready to launch games.
2. Open **Administration → Libraries → Games**. Enable the library, check the mounted path for your [game files](../getting-started/overview.md#where-to-install-games) and choose any platform filters.
3. Open **Administration → Coordinator**. Select a [host](coordinator.md), enable **Gaming**, check the GPU assignment and review the inventory. Verify the runtime, compositor, available images and private bindings before creating a new profile.
4. Test one game on the local network with a regular user. Check the [active session](dashboard.md#active-playbacks), input and sound. Save in the game and test a second launch before relying on its save directory.

## Session isolation

Docker starts games on a dedicated bridge with container-to-container traffic disabled. Game sessions keep the default seccomp and AppArmor policies, a private IPC namespace and only the devices selected for the session. Use images that can start without mounting filesystems or administering the network. Test your Steam, Wine or custom launcher after an update. A driver or launcher that needs extra permissions can fail during initialization.

Each game with audio has a separate PulseAudio server. The game receives its own audio and Wayland sockets. Disconnecting a player leaves the game's audio available for a reconnect. Ending that game stops its audio server. No host audio device, shared sound server or TCP audio port is needed.

The [Docker launch service](coordinator.md#docker-permissions) controls the daemon. A game shares the host kernel and GPU drivers. Use a separate machine or VM for workloads you do not trust. Keep management ports private and apply host firewall rules for outbound access. A separate Docker bridge alone cannot block access to every service reachable from the host.

On Kubernetes the chart adds a policy for the session namespace. It allows input from the runner on UDP 55400–55403, cluster DNS and public IPv4 destinations. Use a network plugin that enforces policies. Review your DNS pod labels and address ranges if they differ from the chart defaults.

## PC games and launch profiles

To install a compatible PC game once, test a new version or grant access to specific players, see [Shared PC games](shared-games.md). For individual store collections, see [My store libraries](../user-guide/games.md#my-store-libraries).

A **runner** supplies an image and a runtime. A **launcher** opens an online store with one of those runners. A **game profile** selects a runner or launcher for a particular game and can override settings such as the launch target, frame rate or memory limit.

Open **Administration → Libraries → Games → Runners**. The built-in list shows Linux, Wine, RetroArch and the five standalone emulator targets. Expand the platform count on RetroArch to see which systems it supports. Switch a runner off to prevent new sessions and hide its launchers. Sessions already running, store selections and player data remain in place.

Use **+** for a custom runner, or duplicate an existing runner from its menu. Choose a unique name, a compatible kind, an image allowed by the server and a launch mode. A launcher inherits its runner's image and protocol. Changing the runner affects all launcher sessions that start afterwards. The runtime host must allow the image repository. Select the platforms the runner can handle and use the game’s profile to assign it.

For a runner using **Per game**, you can enter dedicated save folders such as `data/saves`, one per line. Each path is relative to the game’s home. Shared profiles use title-specific Ludusavi discovery. See [save storage](coordinator-saves.md).

| Launch mode | Intended use |
| --- | --- |
| `gow-app` | A generic application launcher. The image must support the supplied environment and launch target. |
| `none` | A raw container that provides its own startup behavior. |

**Per game** keeps state separate between titles. **Per user** lets several games using the same profile share that user's environment. This is useful for a collection with one launcher or a shared store login. Changing the state scope can change where a game looks for saves. Preserve the existing data first.

An administrator can explicitly publish installed Steam titles to the shared catalog. The import uses that administrator’s own installation list and preserves existing launch targets. Opening a launcher never publishes a game.

On Docker hosts using a private `COORDINATOR_LOCAL_APPS` manifest, a key such as `user/<user-guid>/steam` reuses an existing home for just that account. The owner and image must match. Other accounts use their own isolated state. Unscoped bindings take precedence. Give all entries sharing a writable home the same group so two containers cannot open it together.

### Show launchers on Games

1. Open **Administration → Libraries → Games → Platforms & launchers**. An empty platform selection allows all supported systems. Include PC to make store launchers available.
2. Select the stores to offer and save. An empty store selection hides all launchers. Disabling a store keeps its settings and player data.
3. Grant launcher access to the relevant accounts under **Administration → Users**. The server checks streaming access, the Games library and launcher permission on every start. Only admins have launcher access by default.
4. To change the runner or shared launch options later, select the cog next to the enabled store in **Platforms & launchers**.

| Runner | Launchers |
| --- | --- |
| Linux | Steam, Prism Launcher, itch.io |
| Wine | Battle.net, EA app, Ubisoft Connect, Rockstar Games Launcher, Epic Games, GOG, Amazon Games |

The three direct integrations run [Legendary](https://github.com/Heroic-Games-Launcher/legendary), [gogdl](https://github.com/Heroic-Games-Launcher/heroic-gogdl) and [Nile](https://github.com/imLinguin/nile) in the Wine image. Each player signs in separately. Streamarr shows their store library and asks before installing a title.

**Only enable launchers on a trusted host.** The server operator controls the files and processes that hold store sessions and may gain full access to a signed-in account. Streamarr asks each player to acknowledge this once for each launcher. Closing the stream leaves the player signed in unless they sign out in the launcher.

#### Shared software cache

On first use the API fetches missing runner software over HTTPS, verifies it and publishes it under `/cache/runner-packages`. All players on the server share one copy per version. A session receives only its own packages, mounted read-only. With several Coordinators, mount the same cache at `/cache` and use storage that supports file locking. The API needs write access. Keep the runner cache separate from game libraries and user homes.

First use can take several minutes. Preparation finishes before Streamarr reserves a stream. The player can leave the page and return later. Streamarr retries temporary network failures and rejects incomplete packages or mismatched checksums. If a vendor replaces an installer, update Streamarr to a version with an updated recipe.

The cache covers installers, store tools, emulator packages and selected compatibility tools. Each player keeps their own client installation, account, updates and any game files installed through that client. Steam and other clients may download additional updates inside the private profile.

RetroArch runs a selected ROM directly. Desktop frontends and game managers do not appear in the store list. Existing custom game profiles keep their assigned images.

#### Build runners locally

The standard images share one base with graphics, audio and the Streamarr agent. For local builds run the [builder](https://github.com/luebke-dev/streamarr/tree/main/images/runners) in a matching Streamarr checkout on a Linux x86-64 Docker host.

```sh
python3 images/runners/build.py --list
python3 images/runners/build.py linux wine retro
```

Install the same image versions on each eligible host. Share the Coordinator state directory, including `apps_state` and `player-saves`, on storage that supports file locking across the hosts. Make new session homes writable by UID 1000. Keep the backup vault outside the game mounts. See [save storage](coordinator-saves.md).

#### How detection works

The helper runs inside the selected launcher. It checks installation records in the user's profile and writes a small list of titles and identifiers. The API reads that list under `apps_state/.launcher_inventory`. Each launcher sees only its own report directory. Store credentials, save files and installation paths stay out of the report.

Streamarr can start supported Steam, Epic Games, GOG and Amazon Games titles and Prism instances directly. For other detected games, **Open in** opens the corresponding store. Detection depends on the launcher’s records and supported install folders. Allow a few seconds for the list to update before leaving the launcher. After changing images, open the launcher once to populate the new list.

Store access requires your own account and licenses. Check Linux, Wine and anti-cheat compatibility for each game. A working store does not guarantee that every title can run. Each user can move or hide the row in [Settings → Home and libraries](../user-guide/dashboard.md#customise-a-page).

The launcher marks use [Simple Icons](https://github.com/simple-icons/simple-icons/tree/8bfa5320cbdd23ae5160ec5bb74e8464d1f48480) under [CC0](https://github.com/simple-icons/simple-icons/blob/8bfa5320cbdd23ae5160ec5bb74e8464d1f48480/LICENSE.md) and Material Design Icons, with the Amazon mark from [Font Awesome Brands](https://fontawesome.com/license/free). Trademarks belong to their respective owners.

### Assign a game

1. Open a game’s detail page as an administrator. Choose **Manage media** in the actions menu, then find **Game Streaming**.
2. Set **Runtime**. Enter the **Launch target** expected by the profile, for example a Steam application ID. A runtime can use `{app_ref}` in its environment values to substitute that target.
3. Leave image and resource overrides empty to inherit the profile defaults. Save and launch a new session.
4. To expose multiple entries for one launcher, repeat this on each title with the shared profile. The launcher must understand each target to start different games directly.

Private bindings belong to the game server. Under **Administration → Coordinator → Host settings → Private game environments**, select the new profile icon beside an image to open **Libraries → Games → Runners** with the image filled in. Mounts, account details and private assignments stay on the host. Review the new profile before saving.

### PC runtime settings

Choose **Native Linux**, **Wine**, **GE-Proton** or one of your enabled launchers in the game's profile. Both Native Linux and GE-Proton use the Linux runner image. Picking PC in the player keeps the configured runtime.

| Where | Settings |
| --- | --- |
| Runner | Default resource limits, the GE-Proton version for Linux, or the Wine version and compatibility settings. |
| Launcher | Store startup options and shared defaults for games using that launcher. |
| Game | Executable, arguments, working directory, private working copy, compatibility overrides and limits for the title. |
| Coordinator host | GPU, capacity and permission to use the Steam sandbox. |

Enter absolute paths **inside the container**. Leave the working directory blank to use the folder containing the executable. Arguments support quotes and are never evaluated as shell commands. Clear an override to inherit the parent value.

For Wine, start with the bundled DXVK and VKD3D libraries. Try **NVIDIA NVAPI via DXVK** for titles that use NVIDIA-specific features. If the game needs an exception, use the Wine DLL override syntax, for example `d3d11=n,b`. Keep the Wine prefix under the player's home.

**Private working copy** supports a Windows executable in a read-only installation. The runner copies top-level executables, DLLs and small configuration files into the player's profile. It refreshes changed binaries and keeps local configuration. Subdirectories and other assets are read-only links. The executable must be in the working directory. A directory with symbolic links, over 8,192 entries or more than 512 MiB of files to copy requires a different layout. A game that updates files in its data subdirectories needs a writable installation.

### Wine versions

The Wine runner uses **Included with the runner** by default. This follows the Wine version in the installed image. To keep a working version across image updates, select a specific build in **Game Streaming → Wine version** on the game's detail page. Back up saves before switching, as Wine may update the private Windows prefix.

Set a common default under **Libraries → Games → Runners → Wine**. A launcher can override that default. The game profile takes precedence over both. Select **Use default** to inherit the parent setting, or choose **Included with the runner** to opt out of an inherited pin.

The server downloads [Wine 11.23](https://github.com/Kron4ek/Wine-Builds/releases/tag/11.23) or [Wine Staging 11.16](https://github.com/Kron4ek/Wine-Builds/releases/tag/11.16) on first use and verifies the archive and extracted files. All players share one read-only copy of each version in the [software cache](#shared-software-cache). Each player keeps their own prefix. If verification fails, the launch stops and the other versions stay available.

For a [shared installation](shared-games.md#choose-a-wine-version), select the Wine version when preparing the installation.

### GE-Proton

Set the default version under **Libraries → Games → Runners → Linux**. The server verifies each [GE-Proton](https://github.com/GloriousEggroll/proton-ge-custom) release and the matching [Steam runtime](https://github.com/ValveSoftware/steam-runtime) and caches them across users. A fixed version in the game profile takes precedence. Keep a working build selected for older games. A runtime change can update a Windows prefix, so back up saves first.

- For **Steam**, enable GE-Proton in the launcher settings. Restart Steam and choose the tool in **Properties → Compatibility** for the game. Steam retains its own compatibility tools.
- For a **standalone Windows game**, choose GE-Proton in **Game Streaming** and set the path to the `.exe`. [UMU](https://github.com/Open-Wine-Components/umu-launcher) uses a private `~/.proton` prefix per game. Games moved from Wine may need their saves imported into that prefix.

### AppArmor for Steam and GE-Proton

The [Steam Linux Runtime](https://github.com/ValveSoftware/steam-runtime/blob/master/doc/steamlinuxruntime-known-issues.md) uses a nested sandbox. On some Docker hosts the default policy blocks its user namespace or mount operations. First check whether the launcher works with the default restrictions.

On an AppArmor host the guided installer can install Streamarr's named profile after confirmation. For an existing installation with the matching gaming override, run the following in the project directory on **each** affected Docker host.

```sh
sudo bash streamarr.sh install-valve-profile
```

Set `COORDINATOR_VALVE_SANDBOX=apparmor` in the Compose project's `.env`. Then run `docker compose config -q` and `docker compose up -d --no-deps coordinator-runtime` during a maintenance window. Check that `streamarr-steam` is loaded in enforce mode with `sudo aa-status`.

In **Administration → Coordinator**, select that host and expand **Gaming**. Under **AppArmor and seccomp**, enable **Steam launcher**, **Standalone games using GE-Proton**, or both. The switches apply to new sessions only. If the host has not made the profile available, the administrator cannot turn it on from the browser. Turn either switch off to return those starts to Docker's standard policy.

The runtime pairs the [AppArmor profile](https://github.com/luebke-dev/streamarr/blob/main/deployment/docker/steam/streamarr-steam) with a [seccomp policy](https://github.com/luebke-dev/streamarr/blob/main/services/coordinator/src/runtime/steam/seccomp.json). These grants allow extra operations inside the nested sandbox. Only managed starts on the official Linux image qualify. The outer container runs as UID 1000 with all capabilities dropped and no new privileges. Guest profiles and custom images cannot request it. Avoid disabling confinement globally. On SELinux hosts leave the standard container labels and enforcement in place.

## Network and server limits

In **Administration → Coordinator**, select the host and open the relevant entry under **Host settings**. Save each dialog separately. If another administrator changes the host while you are editing, review your changes before discarding the draft and loading the new values.

- **Network** controls STUN and an optional [custom TURN relay](../getting-started/installation.md#your-own-turn-server). Test a new connection from the intended network. [Streamarr Link](link.md) is optional.
- **Sessions and disconnections** sets the total and per-user session limits. Zero allows unlimited sessions. The Coordinator sets a separate deadline for explicit parking and for unexpected disconnects. Zero parking timeout allows unlimited parking. Zero reconnect or broadcast grace ends that activity immediately after the last device disconnects. Check idle timeout and ticket lifetime separately.



Enable **Include recent container logs when a game exits** only while troubleshooting. The last 80 lines of a game container can include private information. Turn it off when finished.

Set the Android inactivity reminder for all hosts in [Settings → Automation](system-configuration.md#automation).

### Check the game connection

If a game starts but you receive no video, check the [UDP port table](../getting-started/installation.md#udp-ports-for-gaming) for the host running that game. The standard gaming overlay uses dynamic UDP ports. A custom bridge can use UDP 48100–48115.

1. Connect once from the same LAN. In a browser, open `about:webrtc` in Firefox or `chrome://webrtc-internals` in Chromium and find the selected ICE candidate pair. Check whether the received video byte counter increases.
2. Repeat from the network where the problem occurs. If no pair is selected, check firewall rules between the client and the runner, or enable a [game relay](link.md#relay-for-games).
3. A pair with a `relay` candidate uses TURN. If bytes arrive but decoded frames stay at zero, check the selected video codec and client decoder.

### Preview capacity

In the Coordinator’s session limits, **Concurrent preview encoders** caps the number of large game preview encoders on that host. The default is two. Zero disables video encoding for previews. Hardware is preferred. Turn on **Use hardware encoders only** to avoid software encoding. When a slot is unavailable, a single image can still be shown. Small cards use JPEG frames and do not reserve a video encoder. Choose where previews appear in [Cards & overlays](smart-collections.md#live-previews).

## RetroArch

The [RetroArch image](https://github.com/luebke-dev/streamarr/tree/main/images/runners/retro) includes cores built from pinned sources. For other supported systems, the server verifies the core's Libretro signature and caches that version at first use. Supply your own game files and any required firmware.

Compose and Helm select the RetroArch image shipped with your Streamarr version. Check the image under **Administration → Libraries → Games → Runners**. Editing other settings keeps the profile on the installation's release channel. A custom image on the profile or a specific game takes precedence.

## Library layout

Organize ROMs into system directories under the mounted Games library. Streamarr uses unambiguous file extensions directly. For shared extensions such as `.bin`, the nearest recognized system directory helps select the core.

```
games/
├── roms/
│   ├── nes/
│   ├── snes/
│   ├── n64/
│   ├── atari2600/
│   ├── megacd/
│   ├── psx/
│   ├── 3do/
│   └── bios/
│       ├── psx/
│       ├── megacd/
│       └── 3do/
└── <PC game directories>
```

## Supported systems

These are the default platform mappings. The first column describes the system, the second lists example folder names and the third identifies the selected core.

| System | ROM-set folder | Core |
|--------|----------------|------|
| NES / Famicom | `nes`, `famicom` | nestopia |
| SNES / Super Famicom | `snes`, `sfc` | snes9x |
| Nintendo 64 | `n64` | mupen64plus_next |
| Game Boy / Game Boy Color | `gb`, `gbc` | gambatte |
| Game Boy Advance | `gba` | mgba |
| Mega Drive / Genesis | `genesis`, `megadrive`, `md` | genesis_plus_gx |
| Master System | `sms` | genesis_plus_gx |
| Game Gear | `gamegear`, `gg` | genesis_plus_gx |
| Mega-CD / Sega CD | `megacd` | genesis_plus_gx |
| Atari 2600 | `atari2600` | stella |
| PC Engine / TurboGrafx-16 | `turbografx`, `pce`, `tg16` | mednafen_pce_fast |
| PlayStation | `psx` | pcsx_rearmed |
| Arcade | `arcade` | fbneo |
| 3DO | `3do` | opera |
| Atari 5200 | `atari5200` | atari800 |
| Atari 7800 | `atari7800` | prosystem |
| Atari Jaguar | `jaguar` | virtualjaguar |
| Atari Lynx | `lynx` | handy |
| ColecoVision | `colecovision` | gearcoleco |
| Sega 32X | `sega32x` | picodrive |
| Virtual Boy | `virtualboy` | mednafen_vb |

The same image also contains the following cores. Keep shared formats such as ISO, CHD, PKG, RVZ and ZAR in the correct system folder. When the file is ambiguous and has no platform hint the scanner skips it.

| System | Folder | Core |
| --- | --- | --- |
| PlayStation 2 | `ps2` | pcsx2 |
| PlayStation 3 / 4 (experimental) | `ps3`, `ps4` | rpcs3, shadps4 |
| PSP / PlayStation Vita (Vita experimental) | `psp`, `vita` | ppsspp, vita3k |
| Xbox / Xbox 360 (360 experimental) | `xbox`, `xbox360` | xemu, xenia_edge |
| GameCube / Wii | `gamecube`, `wii` | dolphin |
| Wii U | `wiiu` | cemu |
| Nintendo DS / DSi / 3DS | `ds`, `dsi`, `3ds` | melondsds, azahar |
| Game & Watch / Pokémon Mini | `gamewatch`, `pokemini` | gw, pokemini |
| Saturn / Dreamcast / SG-1000 | `saturn`, `dreamcast`, `sg1000` | mednafen_saturn, flycast, gearsystem |
| PC Engine CD / SuperGrafx / PC-FX | `pcenginecd`, `supergrafx`, `pcfx` | mednafen_pce_fast, mednafen_supergrafx, mednafen_pcfx |
| Neo Geo CD / Pocket / Pocket Color | `neocd`, `ngp`, `ngpc` | neocd, mednafen_ngp |
| WonderSwan / Color | `wonderswan`, `wonderswancolor` | mednafen_wswan |
| Channel F / Intellivision / Odyssey² | `channel_f`, `intellivision`, `odyssey2` | freechaf, freeintv, o2em |
| Vectrex / Supervision / Arduboy | `vectrex`, `supervision`, `arduboy` | vecx, potator, ardens |

Use a recognized folder name from the table. For example, use `sms`, `pce` or `megacd` for the corresponding platforms.

### PlayStation 3 and 4 saves

Use a separate RetroArch profile per game. RPCS3 and shadPS4 need a writable system directory, so each player gets one inside the game profile. The runner links only the declared firmware inputs from the read-only BIOS mount. A conflicting file in the profile stops startup so it can be checked without overwriting it.

The usual game backup and restore actions include native saves under each numeric console profile’s `savedata` directory, alongside RetroArch saves and states. Firmware, keys and installed games need separate storage. Back up your BIOS directory independently.

## BIOS files

Open **Administration → Libraries → Games → Runners → RetroArch → BIOS and firmware**. An administrator can search by platform, core or filename and upload a system file to the indicated slot. Select the file you have permission to use. Streamarr supplies no firmware. Replacing an existing file requires a separate confirmation.

The list distinguishes required files, alternatives, optional boot ROMs and sets that depend on the title or region. A file check cannot verify that a particular game will boot. The 3DO check also compares known ROM checksums. A runner without file definitions shows that automatic checks are unavailable.

The API needs write access to the platform's BIOS directory for uploads. When managing files directly on the host, keep the same folder structure. Some systems need additional assets beyond the individual files shown in the UI.

Use one directory per system and the **exact filenames** in the tables below.

```
games/roms/bios/<system>/
```

The backend mounts just the selected system directory read-only at `/system`. Keep the core’s expected subdirectories inside it. Streamarr checks required files before starting the game. Optional firmware can improve compatibility. Restart an affected game after changing system files.

| Folder under `games/roms/bios/` | Required files or directories relative to that folder |
| --- | --- |
| `ps2/` | `pcsx2/bios/` with your own `.bin` BIOS |
| `ps3/` | `PS3UPDAT.PUP` |
| `channel_f/` | `sl31253.bin`, `sl31254.bin` and `sl90025.bin` |
| `vita/` | `vita3k/firmware.pup` and `vita3k/preinst.pup` |
| `psp/` | PPSSPP assets including `PPSSPP/ppge_atlas.zim` |
| `xbox/` | `xemu/mcpx_1.0.bin` and `xemu/Complex_4627v1.03.bin` |
| `gamecube/` or `wii/` | Dolphin Sys files including `dolphin-emu/Sys/codehandler.bin` |
| `dsi/` | `dsi_firmware.bin`, `dsi_bios7.bin`, `dsi_bios9.bin`, `dsi_nand.bin` |

For other systems consult the [core metadata](https://github.com/libretro/libretro-super/tree/master/dist/info) and the [system file checks](https://github.com/luebke-dev/streamarr/blob/main/apps/server/src/streamarr/modules/gaming/services/game_platforms.py).

### PlayStation (`psx`)

The core recognizes the names below. [PCSX-ReARMed](https://docs.libretro.com/library/pcsx_rearmed/) can also use its built-in high-level emulation BIOS with reduced compatibility.

| Filename | Region |
|----------|--------|
| `scph5501.bin` | US (v3.0) |
| `scph5502.bin` | Europe (v3.0) |
| `scph5500.bin` | Japan (v3.0) |
| `psxonpsp660.bin` | from a PSP |

The core also accepts any file whose name starts with `scph`, so other retail dumps (`scph1001.bin`, `scph7001.bin`) work too.

!!! warning "Check the filenames, not just the files"
    A common mistake is having the right BIOS data under a name the core never looks for. A file called `scph7003.bin` may in fact hold the US v3.0 image, but the core searches for `scph5501.bin` first and falls back to high-level emulation when it finds nothing it recognises. Rename each BIOS to the region-appropriate name from the table. Verify with `md5sum` against the [libretro documentation](https://docs.libretro.com/library/pcsx_rearmed/) rather than trusting the filename.

### Mega-CD / Sega CD (`megacd`)

One file per region. The core picks the matching region's BIOS automatically:

| Filename | Region |
|----------|--------|
| `bios_CD_U.bin` | US (Sega CD) |
| `bios_CD_E.bin` | Europe (Mega-CD) |
| `bios_CD_J.bin` | Japan (Mega-CD) |

### 3DO (`3do`)

Any one of these is enough:

| Filename | Model |
|----------|-------|
| `panafz1.bin` | Panasonic FZ-1 |
| `panafz10.bin` | Panasonic FZ-10 |
| `panafz10e-anvil.bin` | Panasonic FZ-10-E |
| `goldstar.bin` | Goldstar GDO-101M |

Some Japanese titles additionally need a Kanji font ROM (`panafz1-kanji.bin`). See the [Opera core documentation](https://docs.libretro.com/library/opera/) for the full list.

### ColecoVision (`colecovision`)

Gearcoleco requires an OS-7 image.

| Filename | Purpose |
|----------|---------|
| `colecovision.rom` | ColecoVision OS-7 ROM |

The core also accepts `coleco.rom` and `os7.u2`. The file must have a valid CRC32 of `3aa93ef3` (8192 bytes); the core rejects a wrong image rather than booting from it. Verify with `md5sum`: the expected hash is `2c66f5911e5b42b8ebe113403548eee7`.

The optional ADAM expansion also uses `eos.rom` and `writer.rom`, which are not required for ColecoVision cartridges.

### Arcade (`arcade`)

The FBNeo core needs the Neo Geo BIOS for Neo Geo titles:

| Filename | Purpose |
|----------|---------|
| `neogeo.zip` | Neo Geo BIOS (stays zipped) |

## BIOS folders are not games

Anything inside a BIOS directory is deliberately excluded from the library. The scanner treats these directory names as support data, at any depth:

```
bios/  BIOS Files/  bioses/  firmware/  system/  system files/
```

Without this, firmware images are imported as media items and show up as playable titles named after the file, for example `scph1001` or `bios CD U`. If you already scanned before adding a BIOS folder, the entries stay in the database until the next scan removes them.

Only **directory** names count, so a game legitimately called `System.nes` is not mistaken for firmware.

## Controllers

If a controller works on the client but a Docker game cannot read its virtual device, check the device's numeric group on the gaming host with `stat -c %g /dev/input/eventN`. Replace `eventN` with the virtual controller's event node. Set `COORDINATOR_VIRTUAL_PAD_GID` to that group in the Compose environment, recreate `coordinator-runtime` with the updated gaming override and start a new session. Coordinator adds this group only to sessions with validated virtual controllers.

Focus the game and press a controller button. In a browser, the Gamepad API supplies the input. Coordinator sends RetroPad packets to the session IP assigned by the container runtime. Keep UDP ports 55400–55403 private to the session network. Each port corresponds to one player, starting at 55400 for player 1. The development stack has a separate internal bridge for RetroArch.

For [Parties](../user-guide/watch-parties.md#play-a-game-together), RetroArch uses its built-in network gamepads. PC games and standalone emulators require [virtual pads](../developer-guide/coordinator.md) on the runner.

| Mode | Server capacity |
| --- | --- |
| One controller passed between remote players | One game session and one pad |
| Remote local multiplayer | One game session, up to four pads and one WebRTC stream per connected device, including spectators |
| Couch Play with built-in multiplayer | One game session, one stream and two to four local controllers |
| Couch Play with independent games | Two to four game sessions, each with a WebRTC stream and controller. Two monitors with two players each still need four sessions. |

Each remote participant needs game access under the account, library and age rules. Budget for encoding, upload and any relay traffic per viewing device. In split screen, temporary guests count toward the host's stream limit. A player using their own account needs a free stream on that account. The same persistent profile cannot be opened twice. Temporary players have an empty game home and only read-only game mounts. Keep store profiles and private saves out of shared mounts.

Check the client settings under **Settings → Cloud Gaming → Controls → Controller**. Test the D-pad and analog sticks separately. See [desktop gamepads](../user-guide/desktop.md#gamepads) and [touch controls](../user-guide/games.md#controller-and-touch-input).

## Disc-based games

Mega-CD, PlayStation, and 3DO titles are disc images. Multi-track games should use a `.cue` or `.m3u` file next to the tracks, not a bare `.bin`, so the core sees the whole disc.

!!! warning "Do not store 3DO or arcade ROMs as 7z archives"
    The Opera and FBNeo cores require uncompressed content, and the image cannot extract `.7z` (no `7z` binary). A `.7z` ROM downloads and mounts fine, then fails at load with:

    ```
    [ERROR] [Content] Failed to extract content from compressed file
    ```

    Extract 3DO and arcade ROMs to `.iso`, `.cue`, or `.bin` and keep `.zip` only where the core supports it (FBNeo reads zipped arcade sets directly).

## Standalone emulators

Streamarr publishes four additional Linux x86-64 runner images for five platforms. These profiles start disabled. Supply your own games and any required firmware and keys. Check each emulator's compatibility list first. An available runner does not guarantee that a commercial title is playable.

1. In **Administration → Libraries → Games → Runners**, enable the runner for the desired platform. Also select the platform under **Platforms & launchers** if that list is restricted.
2. Install any required system files under **BIOS and firmware**. Place each game in its own directory and scan the library.
3. Start the game from its detail page. Switch and both Xbox profiles fetch a verified program package on first use. The Switch 2 and PS5 images include programs built from source.

| Platform | Target | Emulator | Example local file under `games/roms/` |
| --- | --- | --- | --- |
| Switch | `switch` | [Ryubing](https://ryujinx.app/) | `switch/Example/Example.nro` |
| Switch 2 | `switch2` | [NeXo2](https://github.com/NeXoNetwork/NeXo2-emu), early NRO homebrew only | `switch2/Example/Example.nro` |
| PlayStation 5 | `ps5` | [KytyPS5](https://github.com/KytyPS5/KytyPS5), early ELF and ZAR support | `ps5/Example/Example.elf` |
| Xbox One | `xvalkyrie` | [XValkyrie](https://github.com/sammwyy/xvalkyrie) on Wine | `xboxone/Example/AppxManifest.xml` |
| Xbox Series X and S | `xvalkyrie` | XValkyrie on Wine | `xboxseries/Example/AppxManifest.xml` |

Xbox profiles require a trusted unpacked title in its own directory. The runtime executes native code. Review the upstream licences before building or distributing any third-party components. Do not mount an account directory, store installation or a shared firmware tree as a title.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Runtime inventory is missing | Check that Coordinator is running, its API is reachable by the server and both services use the matching signing secret. |
| A launcher opens instead of the game | Check the title's runtime, launch target and image. Some launchers require a separate sign-in. |
| Session opens without video | [Check the game connection](#check-the-game-connection), received frames and codec. |
| RetroArch exits immediately | Check the session container logs for the resolved ROM and core. Verify the file path, firmware mount at `/system` and archive format. |
| A second player cannot start | Check global, per-user and permission limits and any exclusive private binding. |

Inspect session logs locally. Remove session IDs, private paths and credentials before sharing any output.

## Twitch account linking

For direct Twitch broadcasting, an administrator can save the **Public Twitch client ID** under **Settings → Cloud Gaming → Broadcast and session → Twitch**. Register a public application in the [Twitch developer console](https://dev.twitch.tv/console/apps). Use the public client ID for this device authorization flow. Each broadcaster approves their own account.

Keep the server secret stable to preserve access to encrypted credentials. If the panel shows ContentCreatorr, publication is controlled by the connected studio. See [Broadcast a game](../user-guide/games.md#broadcast-a-game).

## Related

- [Games](../user-guide/games.md) for the player-facing experience
- [Libraries](libraries.md) for scanning and platform filters
- [Customise the Games page](../user-guide/dashboard.md#customise-a-page)
