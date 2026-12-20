---
description: Set up the Streamarr desktop client and navigate your library on a TV using couch mode, a controller or a remote.
---

# Streamarr Desktop

The Streamarr desktop app plays your media with a native player instead of a browser
video element, and streams games from the same server. It exists because the browser
cannot do two things the server can serve:

- **High-bitrate video.** The desktop app uses [mpv](https://mpv.io/) for hardware
  decoding. The embedded Linux player currently uses an SDR surface, even on an HDR
  monitor. The server can tone-map HDR video when transcoding to H.264.
- **Game streaming over WebRTC.** Browser WebRTC imposes its own jitter buffer and
  decoder sandboxing and gives no access to hardware decoder interop.

The web interface is unchanged and still works in a browser. The desktop app embeds that
same interface, but the video and the game stream are decoded outside it.

!!! note "Preview status"
    The Linux client has decoded live 5120 × 1440 HEVC and AV1 game streams. Windows tests cover installation, mpv playback and local WebRTC decoding. See [Limits](#limits) for test conditions.

## Installation

Choose the matching Linux or Windows installer from [GitHub Releases](https://github.com/luebke-dev/streamarr/releases). Close Streamarr before installing. For a CalVer beta, download the matching `.sigstore.json` bundle alongside the installer. Use the exact release tag and downloaded filename with Cosign.

```bash
tag=v2026.12.0-beta.2
file="Streamarr_${tag#v}_amd64.deb"  # Use the exact name of the downloaded installer
cosign verify-blob --bundle "$file.sigstore.json" \
  --certificate-identity "https://github.com/luebke-dev/streamarr/.github/workflows/images.yml@refs/tags/$tag" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com "$file"
```

The detached signature verifies the release workflow and the file. Windows may still show an unknown publisher warning because the installer has no Authenticode signature.

### Linux

In a directory containing only the selected package, run `sudo apt install ./Streamarr*.deb` on Debian or Ubuntu, or `sudo dnf install ./Streamarr*.rpm` on Fedora.

The `.deb` and `.rpm` declare the libraries the app links directly, including
`libudev1` and `libgudev-1.0-0` for controller support. A build that forgets one
installs cleanly and crashes on start — which is why
`apps/client/src-tauri/scripts/check_bundle_deps.sh` compares the package's declarations against
the binary's `DT_NEEDED` entries and fails if anything is missing.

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

Streamarr controls a separate mpv process for each playback session using a Windows named pipe.
Game streams use GStreamer for WebRTC and decoding and SDL2 for the game window and input.
A controller and a compatible LightRays host are needed to test gamepad input in a real session.

### mpv is required, and not bundled

The app needs `mpv` on your `PATH`. It is **not** installed as a package dependency,
because whether to bundle it or use the system's is still an open decision (plan task
4.2), and because distributions expect to provide their own.

=== "Debian / Ubuntu"

    ```bash
    sudo apt install mpv
    ```

=== "Fedora"

    ```bash
    sudo dnf install mpv
    ```

=== "Arch"

    ```bash
    sudo pacman -S mpv
    ```

If `mpv` is missing, playback fails with a message saying so rather than playing
silently into nothing.

## Building from source

From `apps/client/`, `tauri build` does everything: it builds the interface, embeds it
into the binary and writes the packages. That is the path the releases are made with.

If you build the Rust part yourself, **enable the `custom-protocol` feature**:

```bash
cd apps/client/src-tauri
cargo build --release --features custom-protocol
```

Without it you get a **development binary**, even with `--release`. Tauri decides at
compile time whether the interface comes from the built files or from a dev server,
and it decides that from this feature, not from the build profile. A development
binary loads `http://localhost:9000` and needs `tauri dev` running beside it; started
on its own it shows a browser error page instead of the app, which reads like a
network problem and is not one.

This is worth the paragraph because it is invisible in the source: `dist/spa` is
complete and the build succeeds either way. The tell is the binary — a development
build contains the string `localhost:9000`, a real one does not.

## First start

1. **Start the app.** A configuration directory is created:
   `~/.config/media.streamarr.desktop/` on Linux.
2. **Enter your server address** on the login screen — for example
   `https://streamarr.example.com`. If your server is on a private network with its own
   DNS, see [Server address and the IP pin](#server-address-and-the-ip-pin).
3. **Log in.** Your session is stored in the operating system's keyring (Secret Service
   on Linux, Credential Manager on Windows), **not** in the app's own files.

## Profiles

A profile is one server plus one user. Profiles live in
`~/.config/media.streamarr.desktop/profiles.json`, one directory each under
`profiles/<id>/`.

`profiles/<id>/mpv.conf` is a normal mpv configuration file, and it is yours to edit.
Everything the app passes on the command line overrides it, so an entry there cannot
fight the app's own settings — but it is also not silently ignored.

```ini
# profiles/standard/mpv.conf
profile=gpu-hq
scale=ewa_lanczossharp
sub-font-size=42
```

### Preferences

| Setting | Default | Meaning |
|---|---|---|
| Start in fullscreen | on | Playback opens fullscreen. See [Window behaviour](#window-behaviour). |
| Ask before transcoding | on | A transcode costs the server far more than a direct play. |
| Audio language | — | An ISO code such as `de` or `en`. `ger` and `deu` are understood too. |
| Subtitle language | — | The same codes; `none` keeps subtitles off. |

Language matching uses an explicit ISO 639-1 ↔ 639-2 table rather than a prefix rule,
because the prefix idea is wrong for German (`ger`/`deu`), French (`fre`/`fra`) and
Spanish (`spa`) — and it silently merges Slovenian (`sl`) with Slovak (`slk`).

## Window behaviour

The player is a **separate window**, not an area inside the app's window, and on Wayland
that means it takes over the screen and the interface window is hidden while you watch.

This is not a preference; it is what Wayland allows. A Wayland client may not position
its own windows — `gtk_window_move()` is ignored by GNOME/Mutter, measured — and GNOME
ships no `layer-shell`, so a positioned overlay is impossible. A window that covered part
of the interface would therefore have to be placed by the compositor, somewhere
unpredictable.

On X11 and Windows, where clients may position their windows, the player appears as a
positioned overlay over the interface instead.

There is a practical consequence worth knowing: **the player window is a normal window**,
so it can be moved, resized or sent to another monitor or workspace with your usual
window controls, and closing it stops playback.

## Playing media

Open a film or episode and playback starts in a separate window. The interface becomes a
status screen: the video is in the player's window, not in the page.

| Key | Action |
|---|---|
| `Space` | Pause / resume |
| `F` | Fullscreen |
| `←` / `→` | Seek 5 seconds |
| `↑` / `↓` | Seek 60 seconds |
| `9` / `0` | Volume down / up |
| `m` | Mute |
| `j` / `J` | Cycle subtitle tracks |
| `#` | Cycle audio tracks |
| `q` | Quit playback |

These are mpv's own defaults; the profile's `mpv.conf` can rebind them.

### Direct Play and transcoding

When the server can send the original file, the app plays it unmodified — no server CPU
is spent and the picture is exactly what is on disk. This is called **Direct Play** and it
is the normal case.

The server transcodes only when it must, for example when the container or codec is one
the client did not claim. A transcode is reported before playback starts, because it can
make the server slow for everyone else sharing it.

The app tells the server what it can play, so the server does not transcode needlessly.
Those capabilities are sent as **query parameters**, not as a request body: the endpoint
ignores a body silently, and the result would be an unnecessary transcode with nothing in
any log to explain it.

### Resuming

Playback continues where you stopped, with three exceptions, because "start where the
user stopped" is wrong more often than it looks:

- **Under 30 seconds in** — those are studio logos, not a viewing position.
- **Inside the credits** — the last 120 seconds, or the last 2 % on a long film,
  whichever is larger. Without this, a film would appear to finish instantly.
- **Marked as played** — your explicit action wins over a leftover position.

If the status screen offers *Start from the beginning*, that override is available before
playback rather than after it.

## Games

Choose **Play** on a game. On Linux with Wayland and libmpv, the game and controls share the main window. The fallback player uses an SDL window.

### Ultrawide screens

While the desktop app is running and signed in, it checks your own game sessions every 15 seconds. In the foreground, the alert offers **Join** and **Take over** when one device is connected. In the background, Streamarr sends a system notification. Open **Continue Watching** to select the session. A game running only on this desktop stays silent. The administrator sets the inactivity reminder interval.

For a 5120 × 1440 display, select HEVC or AV1 if the host and client support it. Open the statistics overlay with **Ctrl+Alt+Shift+S** and check the incoming resolution. LightRays scales a 5120 × 1440 session to 4096 × 1152 when it uses its H.264 fallback. LightRays applies this limit in its H.264 encoding path.

If the overlay already shows 5120 × 1440 and there are black bars at the sides, check the game's display settings. A title screen or cinematic may use a narrower aspect ratio than the game itself.

Check the display refresh rate separately from the stream FPS. The desktop diagnostics show frame pacing, decoder throughput and the active DMA-BUF color path. The Linux client accepts NV12 and P010. For BT.2020 sources tagged PQ or HLG, it maps the image to SDR on the GPU. The current LightRays game capture sends SDR. A 10-bit decoder alone cannot enable HDR passthrough.

### Measuring input delay

Open diagnostics and select **Input → picture**. Wait for a still scene, then turn the camera briefly. The estimate starts when the app sends input and ends at the first visible change in the decoded game image, provided a second game frame confirms the change. PiP and toolbar redraws are excluded. The estimate excludes device polling before transmission and monitor scanout. Camera animation, scene cuts or lack of contrast can distort individual results. Repeat the test in the same scene.

### Game-specific input

Open the game toolbar and select **Customize touch controls**. Switch from the default layout to the current game and open **Mouse and controller**. Relative motion, mouse sensitivity, button swaps, scrolling, stick deadzone and controller mouse mode follow that profile. Switch back to the default layout to use your shared settings again.

### Camera and microphone

Under **Settings → Cloud Gaming → Broadcast and session → Camera and microphone**, choose the devices to use. **Test locally** shows a preview or a level meter for up to 30 seconds. Closing the panel stops capture. Streamarr uses your selection the next time you enable that source. If the device is unavailable, choose another device or the system default.

### In-game shortcuts

In **Settings → Cloud Gaming → Controls → In-game shortcuts**, change the final key of each shortcut. Picking a key that is already in use swaps the two assignments. Reconnect for changes to take effect. F11 remains available. The table shows the defaults.

| Keys | Action |
| --- | --- |
| F11 or Ctrl+Alt+Shift+X | Toggle fullscreen |
| Ctrl+Alt+Shift+M | Show the toolbar and release the mouse. Press again to hide the toolbar and capture the mouse. |
| Ctrl+Alt+Shift+A | Open volume controls |
| Ctrl+Alt+Shift+B | Show broadcast controls |
| Ctrl+Alt+Shift+P | Choose media |
| Ctrl+Alt+Shift+S | Show or hide stream statistics |
| Ctrl+Alt+Shift+D | Minimize the game window |
| Ctrl+Alt+Shift+Q | Choose whether to keep the game active or end the session |

Relative gaming mouse is on by default for new profiles. It lets you keep turning the camera at the edge of the window. If an existing profile stops turning there, enable **Relative gaming mouse** in the desktop streaming settings and reconnect. Turn it off for games that need absolute cursor positioning. The game must have focus to capture the mouse.

### Watching a series during a game

Press **Ctrl+Alt+Shift+P** to open the media picker. Choose an episode from **Continue Watching**. The next available episode starts automatically when the current episode ends. The countdown shows the last ten seconds. Close PiP to stop watching while the game stays open. The Linux client draws the episode over the game. Builds using an external mpv player open a small always-on-top window.

On Linux, press **Ctrl+Alt+Shift+M** to show the toolbar and release the mouse. Drag the video to move it, scroll to resize it, or use the controls beside the picture. Click outside the video to resume game input.

In the media bar, open **Media options → PiP transparency** to see more of the game behind your video. Move the slider from 0% (opaque) to 90% (faint). This preference stays on the device and applies to subsequent episodes. The toolbar and subtitles drawn outside the video keep their own opacity.

Hold **Ctrl+Alt+Shift** while pressing any of these keys in the game window.

| Key | Action |
| --- | --- |
| Space | Pause or resume the episode |
| Left / Right | Seek backward or forward 10 seconds |
| Page Up / Page Down | Previous or next episode |
| I | Skip the marked intro, credits or outro when available |
| U | Mute or unmute the episode |
| V | Switch picture size in the embedded player |
| Backspace | Close the episode and keep playing |

The Streamarr control panel also supports virtual sticks, a trackpad and an on-screen keyboard. Open **Customize touch controls** to move and resize the controls or configure stick lock.

### GStreamer is needed for games, and is not bundled

Games need GStreamer **1.22 or newer** with several plugins: `webrtcbin`,
`rtpjitterbuffer`, the H.264 depayloader and parser, a hardware decoder for your GPU
(`vah264dec` on AMD, `nvh264dec` on NVIDIA, `avdec_h264` as the software
fallback) and `appsink`. Install GStreamer separately using the [Windows instructions](#windows) or your Linux package manager.

On Fedora:

```bash
sudo dnf install gstreamer1-plugins-good gstreamer1-plugins-bad-free \
    gstreamer1-plugins-libav gstreamer1-vaapi
```

If something is missing the app says which element it could not find, rather than
showing a black rectangle.

### Gamepads

The native game window uses SDL2 controller mappings. Focus the window to send input. If A/B and X/Y are reversed, toggle the face-button swap in settings.

With a controller connected, open the game toolbar with **Ctrl+Alt+Shift+M** or the **Guide** button. Select the pointer icon (**Controller mouse mode**) to move the pointer with the left stick. Select it again to return to game controls. **Start** (Xbox Menu) always goes to the game during gameplay, including long presses. Each session starts with mouse mode off.

## Couch mode (desktop only)

The sofa icon in the toolbar switches the interface into a mode driven by a
controller or the arrow keys. It is **desktop only** — in a browser the button is
not shown at all, because there is no controller and no window to fill.

Entering it goes fullscreen; leaving it gives the desktop back.

| Input | Effect |
|---|---|
| D-pad / left stick / arrow keys | Move the highlight |
| `A` / Enter | Open what is highlighted |
| `B` / Escape | Leave couch mode |

Holding a direction repeats after a short delay (400 ms, then every 120 ms). The
delay exists so an ordinary press moves once: without it a single press would
scroll several tiles and land somewhere the user did not aim at.

!!! note "The highlight is geometric, not positional"
    "Right" means *the nearest item to the right*, not "the next item". On a wall
    of posters with rows of different lengths those differ, and pressing right
    would skip a tile.

**If the button is missing**, the app could not reach its own shell — that is a
bug worth reporting, not a setting.

**If a controller does nothing**, check whether one was found: with none
connected the app announces "no controller found" and the arrow keys still work.
A pad whose A/B and X/Y are swapped is using a non-standard layout — see
[Gamepads](#gamepads) above.

## Server address and the IP pin

If your server's hostname does not resolve to the address that actually answers — common
with internal DNS, split-horizon DNS or a VPN that advertises an address it cannot serve
— enter the real address under **IP address** in the profile.

This is deliberately *not* the same as typing the IP as the server address:

- Entering the IP as the address **breaks TLS**, because certificates are issued for
  names, not addresses. The connection is refused rather than silently downgraded.
- Entering the name plus the IP as a pin **keeps the name** for the TLS check and only
  changes where the connection goes. The certificate still has to match, and it still
  does.

Without a pin, a request to a dead address waits for the connection timeout and then
fails — the app reports this as a timeout with the advice to set the pin, rather than as
a generic network error.

## Troubleshooting

### Reporting a problem


**Settings → Report a problem** collects what a diagnosis needs and offers to send
it to your server's log. Before sending, it shows what would be sent: the app
version, the platform, mpv's version and video outputs, whether this build has
GStreamer, the capability claims the app made to the server, and the tail of the
player logs.

What it does **not** include, and cannot be made to include: your tokens, your
server address, your file paths or your machine's identifiers. The report is built
from fixed fields, and the only files it reads are the player's own log files.

If sending fails, the collected text is still on screen so you can copy it into a
message. A report is never sent silently.

### Where the logs are

| What | Where |
|---|---|
| App startup, profiles, tokens | the terminal, if you started it from one |
| mpv | `$XDG_RUNTIME_DIR/streamarr-mpv-<pid>-<n>.log` |
| Your configuration | `~/.config/media.streamarr.desktop/` |

`mpv` writes its own log file rather than being captured through its output
stream. Redirecting its output produced **0-byte files that looked like working
diagnostics** — mpv's `--no-terminal` suppresses exactly the messages worth
keeping — so the log file is the only trustworthy source.


### The window shows a connection error instead of the app

If you built the binary yourself, see
[Building from source](#building-from-source) — this is the `custom-protocol` feature
missing, and it looks like a network fault while the server is fine. A hint that
settles it: a development binary contains the string `localhost:9000`.

```bash
strings /path/to/Streamarr | grep localhost:9000
```

If the app was **installed from a package**, this is not the cause: those are built
with `tauri build` and carry the interface inside them. Check the server address and
the IP pin instead.

### "Playback failed" with no further detail

Check that `mpv` is installed and on your `PATH`:

```bash
mpv --version
```

### The film starts from the beginning every time

If it is under 30 seconds in, that is intended. Otherwise check that progress is reaching
the server: the app reports your position as you watch, and a position the server never
received cannot be resumed from.

### The video plays but the audio does not

Check the audio track, not the volume. Files often carry several tracks and the profile's
language preference decides which one is selected. Look in the player's own log file —
the app passes `--log-file`, so mpv's diagnostics are kept rather than discarded:

```
$XDG_RUNTIME_DIR/streamarr-mpv-<pid>-<n>.log
```

The line `AO: [<driver>]` names the output device mpv chose.

### Nothing loads at all, and the interface stays empty

The app's own log is at `~/.config/media.streamarr.desktop/` (and on stderr). Look for
`Konfiguration:` on startup, which reports where the configuration lives, and for
`Token-Ablage:` right after it, which reports where credentials end up.

### Credentials are not stored in the keyring

The app reports `Token-Ablage:` on startup. If the keyring is unavailable — a headless
session or a container without a Secret Service — the app falls back to a file with
restricted permissions and says so, rather than refusing to run.

### Common cases

**"mpv is not installed"** — the app starts but cannot play anything. Install mpv;
it is deliberately not a hard package dependency, because distributions expect to
provide their own and the app is usable without it for browsing.

**A game shows a black picture** — a decoder or sink element is missing. The app
names the missing element and a package to install, for example
`vaapidecodebin` or `vah264dec`. The set differs by hardware: AMD needs
`gstreamer1-vaapi`, NVIDIA a different plugin, and `wayland` needs
`gstreamer1-plugins-bad-free` for `waylandsink`.

**The window is black but the audio plays** — the video sink was selected for the
wrong display server. On Wayland the app uses `waylandsink`; `glimagesink`, which
the plan originally named, aborts the process when it is handed a Wayland surface.

## Updates

Streamarr Desktop updates itself from the project's release feed — **not** from your
server. That is deliberate, and the reason is worth knowing if you self-host.

The app is a client: your profiles say where *media and games* come from, and there can be
several. The update feed is a fixed address compiled into the bundle. If it pointed at your
instance, then whoever runs whatever server you typed in would decide which code your
computer runs — and with two profiles there would be no way to say which one should. Every
deployment would also have to carry and maintain desktop bundles. Measured: the server does
not check the client's version at all, so app and server versions are genuinely independent
— they happen to read the same number today, but nothing couples them.

The app follows one of two channels:

| Channel | Receives |
|---|---|
| `stable` | Released versions only. The default. |
| `beta` | Pre-releases as well. |

A build whose version carries a pre-release suffix (`2026.3.0-beta.1`) follows `beta`
automatically; everything else follows `stable`. A stable build is **never** offered a
pre-release, even when the pre-release carries the higher number — a channel is a promise,
and the check happens before the version comparison for exactly that reason. A beta build
receives both channels, so it is not stranded when it wants to come back to stable.

An update that is offered is verified against a public key compiled into the bundle; an
unsigned or wrongly signed update is refused. There is no setting to skip that check.

### "It says it is up to date"

The app writes the reason to its log for every check, so the answer does not have to be
guessed. The three possible answers are different and are not conflated:

- **An update is available.** The only case the app shows you anything.
- **There is none.** The log names both versions.
- **This build cannot check** — it was built without an update endpoint or without a
  signing key. That is a build problem, not a network problem, and retrying will not help.

Being offline is not treated as an error. An app that complains about a failed update check
on every start is an app whose messages people learn to ignore — and then a real one gets
ignored too.

## Limits

What has been **measured**, and what has not:

**Verified**

- **Device switching on Linux.** In a test session with a 5120 × 1440 virtual display, Chromium received 4096 × 1152 over H.264. The native client joined at 1920 × 540 and resumed decoding after a forced signaling disconnect. A subsequent takeover released a held button on the virtual Xbox controller. Separate HEVC and AV1 checks decoded 5120 × 1440 in the native client.
- **Live Linux stream.** The desktop diagnostic decoded 1,582 HEVC frames in 29 seconds at 5120 × 1440 over WebRTC from a remote LightRays server. The game reached its login screen. The test used a virtual display and measured decoded frames. It did not measure display latency or sustained frame rate during gameplay.
- **Controller input.** An SDL virtual controller test checked independent stick, shoulder and trigger events, including input held while connecting and release on disconnect.
- The app starts on Wayland, creates its configuration, and stores credentials in the OS
  keyring.
- **Sign-in against a live instance, and the session surviving a restart.** After a real
  login the keyring holds the session (694 characters, fields `access_token`,
  `expires_in`, `refresh_token`, `token_type`), and a restart makes **zero** login
  requests while the authenticated home page loads. The refresh token reaches
  `/api/auth/refresh` and nowhere else.
- **A film playing from the real server.** Position advanced from 0.00 s to 2.00 s, and
  mpv's own track list was read back live (`#1 Video h264`, `#1 Audio ger aac`).
- **Deep links.** `streamarr://` is registered with the desktop
  (`xdg-mime query default x-scheme-handler/streamarr` answers `streamarr-handler.desktop`),
  and a URL handed to a running app is received — verified with two processes, where the
  second exits and the first logs the link. A login link naming a foreign `server` is
  refused, with the reason in the log.
- **Update checks reach the release feed without any server.** The feed was fetched from a
  machine with no Streamarr instance, no profile and no token.
- Media playback: direct play from the server's file endpoint, resume at a stored
  position, HDR mode selection, and the address pin reaching a player that has no
  equivalent of `curl --resolve`.
- Bundles: `.deb` and `.rpm` built, their contents inspected, and every directly
  linked library declared — checked mechanically by
  `apps/client/src-tauri/scripts/check_bundle_deps.sh`, which found eight undeclared
  dependencies the first time it ran.
- The extracted AppImage starts. `check_versions.sh` holds the three product
  versions together.

**Not verified**

- **Direct Play.** Not measurable on this instance: it transcodes every `ac3`/`dts`
  track to `aac`, so nothing it serves is playable by copying. The transcode path is
  what ran, and it needed a defect fixed first — the HLS manifest carries the play
  token as a query parameter while its segment URIs are relative, so the query is
  dropped (RFC 3986 §5.3) and every segment answers `401 No play token provided`.
  The player now sends the token as an `Authorization` header for the whole chain.
- **Remote gaming on Windows 10.** The [Preview 4 Windows job](https://github.com/luebke-dev/streamarr/actions/runs/48965097376) tests H.264 over local WebRTC. Ultrawide playback from a remote host with a physical controller remains unverified.
- **Couch mode with a physical controller.** Automated tests cover navigation and key repeat. Physical controller testing remains open.

- **The OIDC/browser login end to end.** The test server has `oidc_enabled: false`, so a
  real browser login cannot be exercised. The link's shape is checked against the server's
  own callback endpoint, read from its sources.
- **Installing an update.** Beta installers are distributed manually. An end-to-end update through the signed feed remains untested.

- **A support report actually arriving.** The command's logic and the dialog are
  tested; no report has been sent to a running server and read back.
- **Interactive Windows installation.** CI silently installs the NSIS package, checks the bundled SDL2 library and opens a responsive app window. The interactive wizard and playback on a Windows 10 machine still need a manual check.

- **AppImage *mounting*.** FUSE does not work in the build container
  (`fusermount` is absent), so the mounted image has never been started. The
  **extracted** AppImage was: through `AppRun` it runs until its timeout is reached
  and reports its configuration. Starting `usr/bin/Streamarr` directly fails with a
  WebKit helper-process error, which is expected — `AppRun` is what sets the paths
  WebKit looks in.
- **macOS.** Out of scope for now.
