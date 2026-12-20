---
description: Stream PC and retro games from your server with Lightrays. Play on Android, desktop or browser with a gamepad or touch controls.
---

# Games

streamarr.media includes a full games library with IGDB metadata — and you don't install anything to play: games run on the server and stream to your browser, Android app or desktop app via **Lightrays**, streamarr.media's cloud-gaming service.

## The Games Library

Open **Games** to launch a title or pick up a recent game under **Continue Playing**. Your library can also show new arrivals, platforms, favorites and trending games from IGDB.

[![Red Dead Redemption 2 and a row of recent games including World of Warcraft Forever and Age of Empires IV](../assets/screenshots/previews/games-800.webp)](../assets/screenshots/games.jpg)

!!! note "The games page needs its own layout"
    Browse pages only use a layout whose **Library** field points at their library, and a fresh install only seeds the `home` layout. The `home` sections are built for video (a trending carousel, genre rows, trailers), so a games library that falls back to `home` shows nothing. Create a layout for the games library and bind it, or use the pencil button in the page toolbar to add sections in place. See [Page Layouts](../administration/page-layouts.md).

Games also show up in the global [search](search.md) with their own results section, and can be added to [lists](lists.md) and marked as [favorites](favorites.md) just like movies and shows.

### Metadata

Game metadata comes from the **Internet Game Database (IGDB)** and includes:

- Title and description
- Cover art and screenshots
- Release date
- Genres and platforms (shown as chips with platform logos on the detail page)
- Developers and publishers
- Ratings and game modes

## Playing a Game

1. Open a game's detail page and press **Play**.
2. Choose the resolution for this session. The picker starts with your device preference. Changing it here leaves that preference intact.
3. Choose a platform if the game has several versions, then press **Play** or **Download & play**. Joining an existing session skips these choices.

!!! tip "Game and video side by side"
    On desktop and web, choose **Game and video side by side** when starting a new game. On a 5120 × 1440 display, this requests a 2560 × 1440 game. Open **Media** and play a movie or episode to fill the right half. Use **Media options** to switch between side-by-side and picture-in-picture for a 16:9 game. The video quality depends on the source and playback settings.

    If an existing session started in ultrawide format, save your progress and start a new session to change the aspect ratio. Reconnecting can scale the video but keeps the original virtual display.

!!! note "Download & play"
    If the version you picked isn't stored on the server yet, streamarr.media starts downloading it and shows the same waiting screen used for movies and episodes: *"The game is downloading — this can take a moment."* The game launches automatically once the download finishes.

!!! tip "Steam games"
    Games that run on the Steam runtime open in Steam's Big Picture interface inside the stream. You only need to sign in to Steam once — your login and game data are kept per user and shared across all your Steam game sessions.

## Choosing a client

These features describe the current development build. On Linux the native game video and controls share the main Streamarr window. See the [desktop guide](desktop.md#games) for dependencies and shortcuts.

| Feature | Android app | Native desktop | Browser |
| --- | --- | --- | --- |
| Game video | Android WebRTC with WebView fallback | GStreamer and SDL2 | Browser WebRTC |
| LightRays codec selection | H.264, HEVC or AV1 depending on hardware | Auto, H.264, HEVC, HEVC 4:4:4 or AV1 with compatible plugins | H.264 by default |
| Active game preview and join from a live card | Yes | Yes | Yes |
| Take over from a notification | Yes, when a slot is free | Native notification actions where supported | No notification action |
| Keep playing on a second device | Up to two devices per session | Same limit | Same limit |
| Disconnect choice | Keep active or end session | Same options | Same options |
| Physical gamepad and vibration | Android input | SDL2 | Gamepad API, browser dependent |
| Virtual sticks, stick lock, trackpad and keyboard | Touch controls | Control panel | Touch devices with a coarse primary pointer |
| Default and per-game control profiles | Yes | Control panel | Touch controls |
| Guide button and D-pad navigation of the in-game toolbar | Yes | Guide opens the control panel | When the browser exposes Guide |
| Fullscreen and match resolution | Yes | Yes | Yes |
| Automatic bitrate changes based on packet loss | Optional | Optional | Optional |
| Stream diagnostics | Tap status area | Click status area in panel | Click status area |
| Clock, session duration and phone or controller battery | Android toolbar, battery when reported | Clock and duration | Clock and duration |
| Watch a movie or series while playing | In-game video | Embedded on Linux or a separate player window depending on build | Video.js overlay |
| Move and resize video | Drag and layout editor | Control panel and embedded player | Drag and layout editor |
| Seek, change episode or skip marked segments | Yes | Yes | Yes |
| Automatic next episode and available audio or subtitle tracks | Automatic next episode and track selection | Automatic next episode and track selection | Automatic next episode only |
| Music from the in-game media picker | Yes | Yes | Yes |
| Separate game and media levels | Mixer with Android volume controls | Game and media sliders | Game and media sliders |
| Lower game audio during dialogue | Optional | Optional | Unavailable |
| Session notifications and inactivity reminders | With notification access and server settings | System alerts while the app runs | No |

For **5120 × 1440**, use the [native desktop HEVC path](desktop.md#ultrawide-screens) with a compatible host and decoder. Streamarr currently limits the LightRays H.264 encoder path to 4096 pixels wide. Check the incoming resolution in diagnostics.

### Switch devices during a game

Open **Continue Watching** on another device signed in to the same account. A game and its picture-in-picture video share a colored frame with a link icon in the middle. Select the live game card to **join** the existing game. Both devices can send input. A third device cannot connect while both slots are occupied.

[![A single frame connects a live game on the left with its episode on the right](../assets/screenshots/previews/paired-session-800.webp)](../assets/screenshots/paired-session.jpg)

A pulsing multicolor frame marks a running game. With reduced motion enabled the frame stays still. Selecting the card keeps the first device connected and moves sound and picture-in-picture playback to the joining device. Open **Connected devices** in the game toolbar to move sound and PiP back or disconnect the other player. Both devices must run a compatible version. The other player needs to be reachable to process a disconnect. If contact is lost, the remaining player can recover audio after about 12 seconds.

To replace that connection, choose **Take over** in the Android notification or the desktop in-app alert.

During a takeover, the original device stays connected until the new player reports its first frame. LightRays then releases held keys, mouse buttons and controller inputs from the old device. When two devices play together, disconnecting one preserves controls still held by the other.

LightRays fits the outgoing video to each device’s display or selected streaming resolution. It keeps the original aspect ratio and leaves the game and virtual monitor at their existing resolution. For example, a 5120 × 1440 game fits a 1920 × 1080 screen as 1920 × 540 with bars above and below. Moving back to a larger display can recover detail up to the source resolution and codec limit.

On desktop, closing the game window or pressing **Ctrl+Alt+Shift+Q** opens the same dialog. In a browser, use **Disconnect** or navigate back within Streamarr. Closing the browser tab bypasses the dialog. **End session** stops the game for everyone connected.

On Android, use **Take over** in the notification to replace the other connection. The notification also lets you end your own session. The persistent notification stays hidden when this phone is the only connected device. The administrator controls the inactivity reminder separately.

| What you want to keep | What happens when you switch |
| --- | --- |
| Running game | Join the live session. Choose **Disconnect** → **Keep active** before you leave. Wait for the player to close, then open the live card on the next device. Save in the game before ending a session. |
| Episode, movie or song | All three players can restore the current item, playback position and pause state. Music resumes with the current song only. |
| Video size and position | Saved with the selected control layout. Use the same synced profile on both devices. |
| Audio mix | The session restores the game and video or music levels when the server supports them. System volume stays local. |
| Audio and subtitles | Android and native desktop players match available tracks by language. The receiving player keeps its default when a language is unavailable. |

The device playing audio reports progress every 2.5 seconds and when you pause, resume or seek. When switching devices, Streamarr estimates the current position from the age of the last report if it is at most 12 seconds old. Paused media and sessions left with **Keep active** resume at the saved position. Buffering and network delays can affect accuracy. The server keeps the playback information for the configured game session timeout and removes it when the session is released.

### Android push notifications

Android automatically registers for media session updates at sign-in and for game session updates when the account has gaming access. Allow notifications in Android to see session cards.

- **Direct** maintains a WebSocket to your server and shows a silent Android connection notification. This connection indicator is separate from the game card. No Google services are required.
- **Firebase** receives an update signal through the push bridge. The official bridge is free for self-hosted users, with up to 500 notifications per device token per day, resetting at midnight UTC. No Link subscription is required. The phone loads the session details and preview directly from your server. It must still be able to reach the server outside your home network.

If push is unavailable, the app continues periodic checks. Android may defer these in the background. After a force stop, open the app again.

## Controls During a Session

On supported hardware, choose up to **120 FPS** in the game stream settings. The status area shows the current frame rate, latency and bitrate. A high refresh rate display, a fast decoder and enough bandwidth help maintain the target.

[![A Pixel showing the touch gamepad and a 120 FPS game stream](../assets/screenshots/previews/rdr-android-touch-800.webp)](../assets/screenshots/rdr-android-touch.jpg)

Tap the gamepad icon to hide the touch controls. When a movie or episode is playing alongside the game, its playback controls sit just below the main toolbar.

[![An episode plays over the game with the touch controls hidden](../assets/screenshots/previews/rdr-android-pip-800.webp)](../assets/screenshots/rdr-android-pip.jpg)

In a desktop browser, click the video to capture the mouse. **Lock Mouse** captures relative movement and **Esc** releases it. **Fullscreen** changes the local view. **Match resolution** asks the host to resize the stream and can briefly interrupt the picture.

On Android, tap an uncovered area of the game or press the controller's **Guide** button to show the toolbar. Tap the battery, clock, duration, FPS or ping to toggle diagnostics. **Media** opens the picker. The video controls appear below the toolbar during playback. Use the layout editor to resize the video. The video moves below the toolbar while it is open and returns to its saved position when it closes. Double-tap the video to pause or resume. Swipe vertically in its right quarter to adjust video volume. Drag from the middle to move it. Locking the Android toolbar also locks the video position. Double-tap and volume gestures still work.

Open the sliders icon and expand **Game toolbar** to choose which details and shortcuts to show on this device. The status button opens diagnostics with the stream quality rating. Android and browser diagnostics include average FPS and received game video data for the current connection. Data totals exclude audio, the companion video and network overhead.

Android offers two optional limits under **Save energy**. Battery Saver, severe thermal stress or a battery level of 20% or less while unplugged can limit the game to 30 FPS and 8 Mbit/s. A separate slider limits game bitrate on cellular networks. Both are off by default. When conditions change, the player restores your configured limits.

Use **Media** for video or music and **Volume** to balance game and media audio. Automatic bitrate uses the stream resolution and frame rate. At 60 FPS the default is 10 Mbit/s for 720p, 20 Mbit/s for 1080p and 40 Mbit/s for 1440p. A manual target overrides this calculation. **Adaptive bitrate** reduces the target after two consecutive samples with at least 2% packet loss or one sample with at least 10% loss. After a reduction it waits two samples before cutting again. Below 75% of the target, six healthy samples restore a quarter of the gap. Closer to the target, it increases by 5% of the configured bitrate after 12 healthy samples. Recovery requires less than 0.5% loss and advancing frames when frame counts are available. Live bitrate changes require a compatible host encoder.

### Controller and touch input

With the Android on-screen gamepad enabled, game vibration effects play through the phone. Open **Customize touch controls** to toggle **Phone vibration** or adjust its strength. A connected gamepad takes priority. Both use the same vibration setting.

When you switch apps on Android, the system picture-in-picture window shows the playing episode or movie on its own. If the video is paused or no video is open, it shows the game without controls or toolbars. Both virtual sticks return to neutral when you switch apps, even if you locked them. Return to Streamarr to restore your layout. Android must allow picture-in-picture for Streamarr.

On Android the controls can reach both edges of the screen, including the camera side. Increase the horizontal inset in the layout settings if the camera covers a button. In the native desktop window, **Guide** opens the control panel. Use either stick or the D-pad to navigate, **A** to select and **B** to go back. Press **Guide** again to return to the game. In browsers that reserve **Guide**, use **Ctrl+M** to toggle the toolbar.


In a browser, focus the stream and press a controller button. If the right stick moves the camera and also activates a shoulder button, check whether a controller remapper is running. Streamarr sends stick movements, shoulder buttons and analog trigger pressure separately. The [desktop app](desktop.md#gamepads) uses SDL2 for controller input.

On a touchscreen with a coarse primary pointer, open the stream toolbar to show or hide the on-screen gamepad. A connected controller takes priority and hides the touch controls. You can steer with both thumbs and hold a shoulder button or trigger at the same time. Switching away from the stream releases held controls.

### Per-game layouts

Open the touch control settings and switch from the default layout to the current game. Move the D-pad and face buttons as groups, resize controls or set the stick lock threshold. Save the layout to reuse it when the game starts. Signed-in users can sync these profiles across clients. Changing an individual game layout leaves the default intact.

## Gaming Settings

Under [User Settings](settings.md) you'll find two sections that only affect game streaming:

- **Cloud Gaming** — choose your **Keyboard Layout** and **Mouse Speed** for streaming sessions.
- **Controller** — gamepad behaviour for retro game sessions: **Analog stick deadzone** and **D-Pad mode** (D-Pad, left analog stick, or right analog stick).

Changes apply to your next session.

## Availability & Limits

!!! warning "Server-side feature"
    Cloud gaming has to be set up by your administrator (it needs a GPU-equipped streaming service). Administrators configure ROM folders, BIOS files, and emulator cores in [Retro Game Streaming](../administration/game-streaming.md). They can also limit how many game streams your account may run at once, or disable game streaming for an account entirely, and on servers with paid plans it may be part of a specific [membership](membership.md) tier. If **Play** fails with a permission error, contact your admin.

## Broadcast a game on Twitch

Open **Settings → Gaming → Twitch** and choose **Connect with Twitch**. Confirm the displayed code on Twitch. If the button is missing, ask your admin to [configure the public client ID](../administration/game-streaming.md#twitch-account-linking). You can also use a manual stream key for broadcasting only.

When you link an account, two switches control automatic updates. The first sets the title to the game name and changes the category only on a unique match. The second replaces the current Twitch tags with tags based on the title and genres. Both are enabled by default. Changes persist on Twitch after the broadcast ends.

In the game toolbar, select **Twitch** to open the controls. **Go live** publishes game video and game audio from the server. **Sending** indicates an active upload. **LIVE** means Twitch has also reported the linked channel online. Choose **Stop** to end the broadcast.

**Chat** shows incoming messages locally. Your chat overlay, companion media, touch controls and microphone stay out of the broadcast.

## Next Steps

- [Streaming & Playback](streaming.md) — how video streaming works
- [Lists & Collections](lists.md) — organize games into lists
- [User Settings](settings.md) — all per-user preferences

## Facecam and microphone with ContentCreatorr

During a live ContentCreatorr game broadcast, open the broadcast bar and select the camera or microphone icon. Grant the requested permission on that device. Both start off. Select the same icon again to stop sharing. A red indicator remains visible while the bar is hidden. Use headphones to prevent microphone pickup of game audio.

ContentCreatorr adds the facecam in the upper right and mixes your microphone into the public program, including enabled recordings and clips. The local game view shows a preview of the same camera crop, even when the controls hide. The preview lets touches pass through and moves aside for the media window. Its placement does not change the public broadcast. Switching apps, entering Android system picture-in-picture or ending the stream stops sharing. Enable the inputs again when you return. The feature requires the configured studio owner and a secure app or browser context.

**Settings → Gaming → ContentCreatorr → Remove facecam background** is enabled by default for the next camera activation. The local preview always shows the original camera crop. ContentCreatorr receives that crop, removes the background on the server, and blends the foreground into the broadcast and its recordings. No extra video stream is downloaded for the preview. Keep sensitive items out of view because segmentation can make mistakes. Update ContentCreatorr first, as older servers cannot accept background removal requests.
