---
description: Install Streamarr for Linux or Windows, check video and gaming dependencies, use a controller and learn desktop shortcuts for games and companion media.
search:
  boost: 1.6
---

# Desktop app

The desktop app combines the Streamarr library with native playback and game streaming. Choose the instructions for the computer that will **play** the stream. The [server](../getting-started/installation.md) can run on a different machine.

[![Streamarr Home in the Linux desktop app](../assets/screenshots/previews/desktop-home-800.webp)](../assets/screenshots/desktop-home.jpg)

## Installation

Choose the matching Linux or Windows installer from [GitHub Releases](https://github.com/luebke-dev/streamarr/releases). Close Streamarr before installing. When upgrading from Beta 6 to a release candidate, install the new package manually once. The Beta 6 updater cannot read RC tags. Download the matching `.sigstore.json` bundle alongside the installer. Use the exact release tag and downloaded filename with Cosign.

```bash
tag=v2026.12.0-rc.3  # Use the exact published tag you selected
file="Streamarr_${tag#v}_amd64.deb"  # Use the exact name of the downloaded installer
cosign verify-blob --bundle "$file.sigstore.json" \
  --certificate-identity "https://github.com/luebke-dev/streamarr/.github/workflows/images.yml@refs/tags/$tag" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com "$file"
```

The detached signature verifies the release workflow and the file. Windows may still show an unknown publisher warning because the installer has no Authenticode signature.

### Linux

Use a package for your distribution, run the AppImage from a writable folder or install the Flatpak for your account. Choose an x86-64 download available on the release you selected. Run these commands in a directory containing just that installer.

=== "Debian or Ubuntu"

    ```bash
    sudo apt install ./Streamarr*.deb
    ```

=== "Fedora"

    ```bash
    sudo dnf install ./Streamarr*.rpm
    ```

=== "AppImage"

    ```bash
    chmod +x ./Streamarr_*.AppImage
    ./Streamarr_*.AppImage
    ```

    Keep the file in a folder you can write to so Streamarr can replace it during an update. Use a recent distribution with FUSE support.

=== "Flatpak"

    ```bash
    flatpak install --user --bundle ./Streamarr_*.flatpak
    flatpak run dev.luebke.streamarr
    ```

    Use Flatpak 1.16 or later. Allow Flatpak to install the GNOME runtime from Flathub if prompted. The app comes from the GitHub release. It stores its own profile in `~/.var/app/dev.luebke.streamarr/config/media.streamarr.desktop`.

The Linux build uses **libmpv** and a Wayland surface to display movies and episodes in the app window. Use a Wayland session for this player. For DEB and RPM installations, make sure GStreamer has the WebRTC plugins and a decoder for the chosen game stream codec. AppImage and Flatpak include the playback libraries or supply them through their runtime.

### Windows

Use the [Windows x64 installer](https://github.com/luebke-dev/streamarr/releases) after setting up the runtime dependencies.

1. Install the complete [GStreamer MSVC x86_64 runtime](https://gstreamer.freedesktop.org/documentation/installing/on-windows.html).
   Streamarr needs GStreamer's DLLs at startup. The development package is only needed to compile the application.
2. Add the runtime's `bin` folder, usually `C:\gstreamer\1.0\msvc_x86_64\bin`, to your Windows user `Path`.
3. Install [mpv for Windows](https://mpv.io/installation/) and add the folder containing `mpv.exe` to the same `Path`.
4. Open a new PowerShell window and run the checks below. Each command should print version or plugin information.
5. Run the Streamarr setup executable and connect to your server.

```powershell
mpv.exe --version
gst-inspect-1.0.exe webrtcbin
gst-inspect-1.0.exe avdec_h264
gst-inspect-1.0.exe nicesrc
```

On Windows, video uses a separate mpv process. The Linux and Windows players can differ in window behavior and in which overlays they support.

## First start

1. Enter the HTTPS address of your Streamarr server, including any port. Use a certificate trusted by this computer. The app rejects plain HTTP even on a home network. Replace any old HTTP profile with your server’s HTTPS address and sign in again.
2. [Sign in](account.md). If your server is registered with Link, you can approve a QR code from a phone that is already signed in.
3. Start a known local movie or episode. Check sound, subtitles, seek and resume before testing an on-demand download.

To change servers, use **Settings → Server Connection → Save & Reconnect**. Reopen [My Devices](devices.md) to name the computer for remote control.

### Window behaviour

If you want Streamarr to stay available for remote control, start the app with `--tray` on a desktop with a system tray. Closing the window hides it while the tray is available. Use the tray menu to reopen or quit Streamarr. Add `--background` to launch with the window hidden. Opening Streamarr normally brings the window back.

### Profiles

The desktop app stores its connection and playback preferences on this computer. The default profile is `standard`. Use [Settings](settings.md) to change playback preferences. Game controller layouts are separate and have their own [per-game settings](games.md#per-game-layouts).

??? info "Where desktop preferences are stored"
    Look for `profiles.json` and `profiles/standard/mpv.conf` inside the application configuration directory. The usual locations are `$XDG_CONFIG_HOME/media.streamarr.desktop` (normally `~/.config/media.streamarr.desktop`) on Linux and `%APPDATA%\media.streamarr.desktop` on Windows. The player reads the active profile’s `mpv.conf`. Restart playback to test changes.

    Streamarr tries the operating system keyring first. If it is unavailable the desktop shell can fall back to `tokens.json`. Keep this directory private. Never attach it to a support request.

## Playing media

The [player controls](streaming.md#player-controls) include seeking, track selection, playback speed where available and per-episode navigation. A gray previous button at the start of a series is expected. On the embedded player, move the pointer over the timeline to see a preview if the server has generated one.

With the player focused, press **A** to play or pause. Use **LT** and **RT** for the previous and next episode or playlist item. The [gamepad legend](streaming.md#gamepad-shortcuts) shows which actions are available.

With download permission, you can [save movies, TV episodes, music and supported books](devices.md#offline-downloads) on this computer for offline use.

To control playback from a phone, use [Remote Control](devices.md#remote-control). To listen while browsing, open the [audio player](music.md#the-audio-player).

## Games

Open a game and choose the session resolution. Joining an existing session reuses its virtual display. See [Games](games.md) for controller profiles, media playback, broadcasting and the choice to keep a session active.

### Ultrawide screens

On a 5120 × 1440 monitor, choose **Game and video side by side** at launch for a 2560 × 1440 game. Select **Media** to fill the other half. For a full-width game, pick the full display resolution and use picture-in-picture for a companion video.

The display aspect ratio is set at launch. Save in the game and end the session before starting with a different aspect ratio. Scaling a stream on another device keeps the original game display.

### In-game shortcuts

Hold **Ctrl + Alt + Shift** and press one of the keys below. The defaults are also shown under **Settings → Cloud Gaming**. You can change the final key of a shortcut.

| Key | Action |
| --- | --- |
| **M** | Show the toolbar and release the mouse. Press again to capture it and resume mouse input. |
| **P** | Choose a movie, episode or music. |
| **A** | Open the game and media volume controls. |
| **B** | Open broadcast controls. |
| **S** | Toggle diagnostics. |
| **X** | Toggle fullscreen. **F11** also works on its own. |
| **D** | Minimize the game window. |
| **Q** | Open the choice to disconnect or end the session. |

### Watching a series during a game

Use the same **Ctrl + Alt + Shift** modifiers while companion media is open.

| Key | Action |
| --- | --- |
| **Space** | Play or pause. |
| **Left** or **Right** | Seek back or forward ten seconds. |
| **Page Up** or **Page Down** | Play the previous or next episode. |
| **I** | Skip a marked intro or credits. |
| **U** | Toggle media sound. |
| **V** | Change the video size. |
| **Backspace** | Close companion media. |

### Gamepads

Connect a controller and focus Streamarr. The desktop client uses SDL2 controller mappings. You can navigate at either interface size.

| Button | While browsing |
| --- | --- |
| D-pad or left stick | Move the highlight. |
| **A** | Open the highlighted item. |
| **B** | Close a dialog or go back. |
| **X** | Start playback on a supported title. |
| **Y** | Open the on-screen search keyboard. |
| **Menu** | Open [My Lists](lists.md). |

During a game, the controller belongs to the game, including the Menu button. Use the game toolbar to switch mouse mode.

### Couch mode

Open [My account → Appearance](settings.md#appearance) and enable **Couch mode** to enlarge text, artwork and controls on this device. The setting takes effect immediately and survives a restart. Controller navigation works at either size. Press **Esc** to clear the controller highlight.

### GStreamer checks

For games, use GStreamer 1.22 or later. These Linux checks look for the WebRTC element, the ICE transport and an H.264 software decoder. A hardware decoder may be available too.

```bash
gst-inspect-1.0 webrtcbin
gst-inspect-1.0 nicesrc
gst-inspect-1.0 avdec_h264
```

On Debian or Ubuntu, the corresponding packages include `gstreamer1.0-tools`, `gstreamer1.0-plugins-bad`, `gstreamer1.0-nice` and `gstreamer1.0-libav`. Use the Windows checks [above](#windows) on Windows.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| The library opens, but video is missing | On Linux check the Wayland session and libmpv. On Windows check `mpv.exe` in a new terminal. Try a local file before testing transcoding. |
| The game opens, but the mouse cannot turn further | Press **Ctrl + Alt + Shift + M** to release and recapture the pointer. Check relative mouse input under Cloud Gaming. |
| Game video never arrives | Check GStreamer, try H.264 and open diagnostics. For a remote connection ask the administrator to check [game networking](../administration/game-streaming.md). |
| The app closes to the tray | When launched with `--tray` and a tray host is available, the tray menu can reopen the window or quit the process. |

### Reporting a problem

For an app fault, open **Settings → Server Connection → Report a problem**. The preview lists the app version, platform, available player components and any log excerpts. **Send report** sends diagnostics to your Streamarr server log. If delivery fails, you can review the collected text before deciding whether to share it.

For a problem with one particular movie or episode, [report that title from the player](streaming.md#reporting-a-problem).

### Where the logs are

An external mpv process can write `streamarr-mpv-*.log` in the runtime directory (`$XDG_RUNTIME_DIR` on Linux or the temporary directory on Windows). The embedded Linux player can run without an external mpv log. Remove addresses, account details and private paths before sharing diagnostics.

## Building from source

See the [development setup](../developer-guide/overview.md) and [desktop playback notes](../developer-guide/desktop-playback.md) for the Tauri build, required libraries and a local playback check.

## Updates

Open **Settings → Desktop updates** to check the installed version, the server's recommendation and the minimum version it supports. If the section is missing, install the first updater-enabled build manually from [GitHub Releases](https://github.com/luebke-dev/streamarr/releases) using the [installation instructions](#installation). Your server also needs an update if it cannot provide a version range.

**Flatpak** shows the server's version recommendation. To update the standalone bundle, download and verify the new `.flatpak` from GitHub Releases. Close Streamarr and run `flatpak install --user --reinstall --bundle ./Streamarr_*.flatpak` in the folder containing only the new bundle. This preserves your Flatpak profile.

**Other installers, including AppImage**, check after sign-in and every six hours while idle. Streamarr downloads the newest compatible signed package for your installation, up to the version recommended by the connected server. You can turn off automatic checks and downloads on this computer and use **Check now** instead.

- **Stable** offers stable releases only.
- **Beta / RC** also offers betas and release candidates. Switching back to Stable keeps the current app until a newer compatible stable version is available.

After the signature check, Streamarr asks before installing and restarting. Choose **Later** to keep using the app. You can return to **Desktop updates** and choose **Review update**. A pending download stays in memory until you quit. When you accept, Streamarr checks the server's version range again. The operating system may ask you to authorize package installation.

A server upgrade can make a newer client available. A server rollback never downgrades the desktop app. If the installed version is below the minimum and no release fits the selected channel, ask the server operator which version to use.
