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

Open **Administration → Game profiles**. Profiles are shared across hosts. Reuse an existing profile if it already supplies the launcher and storage you want. To add one, select **New game profile**. Give it a unique name, a kind, an image allowed by the server and a launch mode.

| Launch mode | Intended use |
| --- | --- |
| `gow-app` | A generic application launcher. The image must support the supplied environment and launch target. |
| `gow-steam` | Steam Big Picture. Use the built-in Steam profile when appropriate. |
| `none` | A raw container that provides its own startup behavior. |

**Per game** keeps state separate between titles. **Per user** lets several games using the same profile share that user's environment. This is useful for a collection with one launcher or a shared store login. Changing the state scope can change where a game looks for saves. Preserve the existing data first.

An administrator can explicitly publish installed Steam titles to the shared catalog. The import uses that administrator’s own installation list and preserves existing launch targets. Opening a launcher never publishes a game.

On Docker hosts using a private `COORDINATOR_LOCAL_APPS` manifest, a key such as `user/<user-guid>/steam` reuses an existing home for just that account. The owner and image must match. Other accounts use their own isolated state. Unscoped bindings take precedence. Give all entries sharing a writable home the same group so two containers cannot open it together.

### Show launchers on Games

The **Launchers** row opens a store or game collection without adding it to the media catalog. Only administrators have access by default. To grant someone access, go to **Administration → Users**, edit their permissions and enable **Allow access to game launchers**. A store can expose titles outside Streamarr’s library. The server checks the Games library, streaming allowance and launcher permission when opening or rejoining a session. An age limit always blocks launchers for regular accounts.

Everyone with launcher access sees the full grid. Each launcher needs a profile before users can open it. Unconfigured launchers show **Not set up**.

1. Prepare the images on each eligible gaming host. Build only the launchers you need using the command below, or select **Base image without detection** in the profile.
2. In **Games → Launchers**, select **Set up** on a card or choose **Manage → Edit profile**. You can also reuse an existing profile under **Administration → Game profiles**.
3. Check **Launcher on the Games page**. A new preset fills in the image, startup settings and **Per user** storage. For an existing profile, choose **Use Streamarr image** to add detection. Check any host-managed image bindings before switching.
4. Verify the home, mounts and launch options, then save. Clearing the launcher selection disables its card. The profile remains available to configured games.
5. Test sign-in inside the launcher, end the session and open it again. Keep each user’s home private. A separate profile has its own home, so an existing login in another profile may need to be set up again.

A launcher and a game can share the same writable profile. If a game is already using that profile, opening its launcher leaves the game running. Resume the existing session or end it before switching.

#### Build the launcher images

Run these commands from a matching Streamarr checkout on a Linux x86-64 Docker host. The [builder](https://github.com/luebke-dev/streamarr/tree/main/images/launchers) uses pinned [Games on Whales](https://games-on-whales.github.io/wildlife/) bases. The 14 launcher profiles use seven local images. Each image includes the same installation reader.

```bash
python3 images/launchers/build.py --list
python3 images/launchers/build.py steam battlenet lutris
```

This builds two images. Steam gets its own image. Battle.net and Lutris use the same one, along with six other store profiles. Their launch options, logins and installation lists stay separate. An existing profile keeps its selected image until you change it.

Use the Docker daemon that Coordinator uses. On multiple hosts, provide the same images and share the `apps_state` directory. The launcher needs network access to its store. Some stores also need a first-run installation in the user's profile.

| Card | Base image | What opens |
| --- | --- | --- |
| Steam | `steam` | Steam Big Picture. |
| Battle.net, EA app, Ubisoft Connect, Rockstar Games Launcher | `lutris` | The [Lutris](https://lutris.net/) install or play dialog for the selected store. |
| Epic Games Store, GOG Galaxy | `lutris` | The original Windows clients through Wine. The [standard Epic installer](https://lutris.net/games/epic-games-store/) also installs Ubisoft Connect. |
| itch.io | `lutris` | Choose the [Linux installer](https://lutris.net/games/itchio/) in Lutris. |
| Lutris | `lutris` | The Lutris library. |
| Heroic | `heroic-games-launcher` | [Epic Games, GOG and Amazon Games](https://heroicgameslauncher.com/). |
| Prism Launcher | `prismlauncher` | [Minecraft Java Edition instances](https://prismlauncher.org/). |
| ES-DE, Pegasus, RetroArch | `es-de`, `pegasus`, `retroarch` | A collection or emulator menu. Configure access to your own games and required firmware separately. |

#### How detection works

The helper runs inside the selected launcher. It checks installation records in the user's profile and writes a small list of titles and identifiers. The API reads that list under `apps_state/.launcher_inventory`. Each launcher sees only its own report directory. Store credentials, save files and installation paths stay out of the report.

Streamarr can launch games with a supported Steam, Lutris or Heroic ID, and supported Prism instances. For other detected games, **Open in** opens the corresponding store or emulator. Detection depends on the launcher’s records and supported install folders. Allow a few seconds for the list to update before leaving the launcher. After changing images, open the launcher once to populate the new list.

Store access requires your own account and licenses. Check Linux, Wine and anti-cheat compatibility for each game. A working store does not guarantee that every title can run. Each user can move or hide the row in [Settings → Home and libraries](../user-guide/dashboard.md#customise-a-page).

The launcher marks use [Simple Icons](https://github.com/simple-icons/simple-icons/tree/8bfa5320cbdd23ae5160ec5bb74e8464d1f48480) under [CC0](https://github.com/simple-icons/simple-icons/blob/8bfa5320cbdd23ae5160ec5bb74e8464d1f48480/LICENSE.md) and Material Design Icons. Trademarks belong to their respective owners.

### Assign a game

1. Open a game’s detail page as an administrator. Choose **Manage media** in the actions menu, then find **Game Streaming**.
2. Set **Runtime**. Enter the **Launch target** expected by the profile, for example a Steam application ID. A runtime can use `{app_ref}` in its environment values to substitute that target.
3. Leave image and resource overrides empty to inherit the profile defaults. Save and launch a new session.
4. To expose multiple entries for one launcher, repeat this on each title with the shared profile. The launcher must understand each target to start different games directly.

Private bindings belong to the game server. Under **Administration → Coordinator → Host settings → Private game environments**, select the new profile icon beside an image to open **Game profiles** with the image filled in. Mounts, account details and private assignments stay on the host. Review the new profile before saving.

## Network and server limits

In **Administration → Coordinator**, select the host and open the relevant entry under **Host settings**. Save each dialog separately. If another administrator changes the host while you are editing, review your changes before discarding the draft and loading the new values.

- **Network** controls STUN and an optional [custom TURN relay](../getting-started/installation.md#your-own-turn-server). Test a new connection from the intended network. [Streamarr Link](link.md) is optional.
- **Sessions and disconnections** limits total and per-user sessions. Zero means unlimited for a session count. For a reconnect or broadcast grace period, zero means stop when the last device disconnects. Check idle timeout and ticket lifetime separately.
- **Game launch defaults** includes the display name for the server, the built-in Steam image and the compositor for new launches. If offered, **Prefer Vulkan Video (experimental)** lets Coordinator test the selected GPU before launch and fall back when necessary.

Enable **Include recent container logs when a game exits** only while troubleshooting. The last 80 lines of a game container can include private information. Turn it off when finished.

Set the Android inactivity reminder for all hosts in [Settings → Automation](system-configuration.md#automation).

### Check the game connection

If a game starts but you receive no video, check the [UDP port table](../getting-started/installation.md#udp-ports-for-gaming) for the host running that game. The standard gaming overlay uses dynamic UDP ports. A custom bridge can use UDP 48100–48115.

1. Connect once from the same LAN. In a browser, open `about:webrtc` in Firefox or `chrome://webrtc-internals` in Chromium and find the selected ICE candidate pair. Check whether the received video byte counter increases.
2. Repeat from the network where the problem occurs. If no pair is selected, check firewall rules between the client and the runner, or enable a [game relay](link.md#relay-for-games).
3. A pair with a `relay` candidate uses TURN. If bytes arrive but decoded frames stay at zero, check the selected video codec and client decoder.

## RetroArch

The retro profile runs supported ROMs using the cores bundled in the [RetroArch image](https://github.com/luebke-dev/streamarr/tree/main/images/retroarch). Supply your own game files and any required firmware.

Compose and Helm select the RetroArch image shipped with your Streamarr version. Check the image under **Administration → Game profiles**. Editing other settings keeps the profile on the installation's release channel. A custom image on the profile or a specific game takes precedence.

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

## BIOS files

Some systems require specific firmware for particular games or regions. The server maps the folders below to the system directory inside RetroArch. Check your selected core’s firmware requirements.

Put them here, one folder per system, using the **exact filenames** in the tables below:

```
games/roms/bios/<system>/
```

The backend mounts just the selected system directory read-only at `/system`. Keep the core’s expected subdirectories inside it. Streamarr checks required assets for the newer cores before starting the game. Existing profiles such as PlayStation may let the core handle missing firmware. A successful check confirms that files exist and says nothing about the compatibility of a particular title.

| Folder under `games/roms/bios/` | Required files or directories relative to that folder |
| --- | --- |
| `ps2/` | `pcsx2/bios/` with your own BIOS |
| `ps3/` | `PS3UPDAT.PUP` |
| `vita/` | `vita3k/firmware.pup` and `vita3k/preinst.pup` |
| `psp/` | PPSSPP assets including `PPSSPP/ppge_atlas.zim` |
| `xbox/` | `xemu/mcpx_1.0.bin` and `xemu/Complex_4627v1.03.bin` |
| `gamecube/` or `wii/` | Dolphin Sys files including `dolphin-emu/Sys/codehandler.bin` |
| `dsi/` | `dsi_firmware.bin`, `dsi_bios7.bin`, `dsi_bios9.bin`, `dsi_nand.bin` |

For other systems consult the [core metadata](https://github.com/libretro/libretro-super/tree/master/dist/info) and the [system file checks](https://github.com/luebke-dev/streamarr/blob/main/apps/server/src/streamarr/modules/gaming/services/game_platforms.py).

### PlayStation (`psx`)

The core only looks for these names. If it finds none, it falls back to a built-in high-level emulation BIOS, which lowers compatibility and is not recommended:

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

Gearcoleco marks its OS-7 image as mandatory, so this is the one cartridge-era system that needs a BIOS:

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

## Experimental standalone emulators

These are local build targets for Linux x86-64. Streamarr supplies no console firmware, games or keys. Use only software and files you have permission to run. The profiles are opt-in. The catalog can list a platform even if no host has a suitable image.

1. In **Administration → Game profiles**, create a profile and choose a **Console profile**. Keep the preset name and the per-game storage scope.
2. Run the displayed build command from the matching source checkout on every gaming host that may receive this game. The targets share the graphics layer. Only the standard RetroArch image is published automatically.
3. Save the profile and scan your games library. Add one game per directory. The platform picker requires a local file matching the profile. A configured profile still requires an installed image, compatible graphics and working upstream support.

| Platform | Target | Emulator | Example local file under `games/roms/` |
| --- | --- | --- | --- |
| Switch | `switch` | [Ryubing](https://ryujinx.app/) | `switch/Example/Example.nro` |
| Switch 2 | `switch2` | [NeXo2](https://github.com/NeXoNetwork/NeXo2-emu), early NRO homebrew only | `switch2/Example/Example.nro` |
| PlayStation 5 | `ps5` | [KytyPS5](https://github.com/KytyPS5/KytyPS5), early ELF and ZAR support | `ps5/Example/Example.elf` |
| Xbox One | `xboxone` | [XValkyrie](https://github.com/sammwyy/xvalkyrie) on Wine | `xboxone/Example/AppxManifest.xml` |
| Xbox Series X and S | `xboxseries` | XValkyrie on Wine | `xboxseries/Example/AppxManifest.xml` |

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
