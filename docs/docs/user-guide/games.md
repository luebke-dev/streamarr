---
description: Stream PC and retro games from your server with Coordinator. Play on Android, desktop or browser with a gamepad or touch controls.
---

# Games

[Coordinator](../administration/game-streaming.md) runs games on your server and sends video and sound to your device. You need a configured game, a compatible runtime and permission to play. A catalog entry from IGDB supplies artwork and details only.

## The games library

Open **Games** to launch a title or pick up a recent game under **Continue Playing**. Your library can also show new arrivals, platforms, favorites and trending games from IGDB.

[![Red Dead Redemption 2 and a row of recent games including World of Warcraft Forever and Age of Empires IV](../assets/screenshots/previews/games-800.webp)](../assets/screenshots/games.jpg)

If the Games page has no rows, try [Search](search.md). You can [add sections](dashboard.md#customise-a-page) to the Games page in **Settings → Home and libraries**.

[IGDB](../administration/plugins.md) provides game descriptions, covers, screenshots, release dates, genres, platforms, studios and ratings. What you see depends on the matched title.

When IGDB links editions of the same game, you can search by either name and open a single card. Streamarr prefers an installed edition. Use **Game edition** on the detail page to switch versions. Each edition keeps its own launch settings, downloads and saves.

If a title has several ROMs, choose **ROM version** on its detail page. Compare the region, language and revision shown for each file. Streamarr remembers your choice for your account. Starting the same game from another screen uses that selection.

## Opening a launcher

**Games → Launchers** shows the stores your [administrator has enabled](../administration/game-streaming.md#show-launchers-on-games) for your account. Choose a store and a resolution. The first launch may take longer while Streamarr downloads and verifies the installer. Complete any installation prompts and sign in directly in the store window. Keep the default installation folder so the next start can find the client.

**Only sign in on a server you trust.** The administrator can access your saved session and may gain full access to your store account. The first time you open each launcher, Streamarr asks you to confirm that you trust this server. Sign out in the launcher to end your store login.

Steam opens in Big Picture. When GE-Proton is available, choose it in a game's **Properties → Compatibility**. Windows launchers such as Battle.net run through Wine.

For Epic Games, GOG and Amazon Games, choose **Sign in**. Scan the QR code or copy the link into your own browser. Check the store address before signing in. Enter your password and two-factor code only on the store’s website.

- For Epic, copy the `authorizationCode` value or the complete JSON response.
- For GOG or Amazon, copy the final address from the browser’s address bar.

Paste the result in the private launcher window and choose **Continue**. Treat the response as a secret. Never share it in chat or screenshots. Steam uses its own Big Picture sign-in and Battle.net uses its normal login window.

Select a title in the list, choose **Install** and confirm the download. Installed titles offer **Play**. You can refresh the library or sign out from the same list. Games, subscriptions and store accounts are separate from Streamarr.

Selecting a launcher with an active session lets you resume it. A launcher login does not start a broadcast automatically. If you are already broadcasting, stop sharing before entering account details.

Let the launcher finish installing the game and give it a few seconds to update the list. Return to **Games** and select the installed count next to **Launchers**. **My installed games** shows your personal collection. Select a play icon to start a title directly. **Open in** takes you to the launcher so you can select the game there.

You can still start a configured game directly from its poster. Your personal installations stay separate from the shared library.

## My store libraries

In **Games → Launchers**, open the cloud sync button for **My store libraries**.
Connecting is optional. Your store library may contain games you have never
installed on this server.

- **Steam** asks for your 17-digit Steam ID and Web API key each time you
  sync. Use a server you trust. Streamarr sends the request to Steam and
  discards the key. If Steam returns a private or incomplete library, check
  your game details visibility and API access. Family sharing can remain
  unknown.
- **Epic Games, GOG and Amazon Games** use your private launcher profile.
  Choose **Connect in launcher** or **Refresh in launcher**. Sign in there
  if asked. Return to this list to see the result. If the launcher was
  already running, end it and open it again for the new sync.

Read each row as three separate checks.

| Check | What it means |
| --- | --- |
| Store access | The store reported the game in your library or explicitly confirmed shared access. Missing, failed or stale results show **Access unknown**. |
| Installed in profile | The scan found a personal installation. You can open a supported game directly from the list. An unavailable scan leaves this status unknown. |
| Server build | An administrator has published a matching store product. Check the edition and the required access. A copy from another store can have different requirements. |

A shared store build needs a recent sync. Refresh after 24 hours. An
administrator must also grant you access to that edition. You may still need
a personal installation or a separate licence.

The synced list starts private. Use the sharing switch in each store to
show its titles, host when known and installation status to administrators.
Turn sharing off to withdraw access. **Disconnect** removes the synced list
and keeps your launcher, installed games and saves. Sign out in the store
itself to end its login.

## Shared PC games

**Awaiting installation** means an administrator still needs to prepare
or verify the files. A ready notification is separate from an indexer
match. When the game is ready, use the usual **Play** button.

Your profile, save folders and changes are personal. An update can become
available while a session is parked. Resume to continue on that session's
version, or exit and start again to switch. A parked session still uses
a player slot.

Use **Reset my mods** on the game's detail page after ending your sessions
if the administrator has set up mod folders. Your next launch uses a fresh
folder for this version. Other players' changes and your saves stay intact.
[Back up your progress](#back-up-and-restore-a-game) before changing versions.

## Back up and restore a game

Open the save icon on the game's detail page or beside a directly playable game in **My installed games**. Check the selected edition and ROM first. **Game saves** lists your own dated versions, their size and the result of the last operation.

- Choose **Back up now** after saving in the game and exiting it. A parked session still uses the profile.
- Turn on **Back up automatically on game exit** and save to keep future changes. Disconnecting a device leaves the game running and does not trigger a backup.
- Keep between 2 and 30 versions per game. The default is 10. Streamarr applies a lower limit after the next successful backup.
- Choose a version to see which files will be added or replaced. Confirm the restore to apply it. Streamarr first takes a recovery snapshot of existing saves. Additional files stay in place. If the saves change after the preview, review them again.

Backups require a supported game and a private profile on a Docker host. A game can keep progress in a store cloud, registry or unsupported location. Check the [storage guide](../administration/coordinator-saves.md) before relying on backups.

## Playing a game

1. Open a game's detail page and press **Play**.
2. Choose the resolution for this session. The picker starts with your device preference. Changing it here leaves that preference intact.
3. Choose a platform if the game has several versions, then press **Play** or **Download & play**. Joining an existing session skips these choices.

!!! tip "Game and video side by side"
    On desktop and web, choose **Game and video side by side** when starting a new game. On a 5120 × 1440 display, this requests a 2560 × 1440 game. Open **Media** and play a movie or episode to fill the right half. Use **Media options** to switch between side-by-side and picture-in-picture for a 16:9 game. The video quality depends on the source and playback settings.

    If an existing session started in ultrawide format, save your progress and start a new session to change the aspect ratio. Reconnecting can scale the video but keeps the original virtual display.

Opening a game without a playable source can trigger a release search across supported platforms. An IGDB listing alone does not make a game available. With a matching release, a compatible downloader and the necessary permissions, **Choose a version** shows your options.

- **Download & play** waits for the selected version to be ready before starting the game.
- **Download** saves a release for a PC or a standalone emulator. PC packages may require [installation approval](#shared-pc-games). Other titles require a matching launcher or emulator and a suitable local installation. You may need to sign in to the store.
- If there is no suitable release, use the availability notification to hear when one appears.

## Play with friends

Open **Parties** in the toolbar. For [play across devices](watch-parties.md#play-a-game-together), choose a shared controller or multiple controllers. After you create the party, browse **Games** and press **Play**. New players start as spectators.

For local play, you can [use a phone as a controller](watch-parties.md#use-a-phone-as-a-controller). Choose [Couch Play](watch-parties.md#couch-play-on-one-device). **Local multiplayer** runs one game with several controllers. **Split screen** runs two to four copies of the same or different games on one monitor. The Linux desktop app under Wayland also supports [multiple monitors](watch-parties.md#multiple-monitors-on-linux), including two games on each of two screens.

## Choosing a client

Choose a client for the available controls and codecs. All three can join a running game, play music or a video alongside it, adjust the two volumes separately and display connection diagnostics. Some options below require a recent client and server.

=== "Android"

    The [Android app](android.md) uses native WebRTC with WebView fallback. Hardware support determines whether you can use H.264, HEVC or AV1. Play with a controller or customize the on-screen gamepad, sticks, trackpad and keyboard.

    Tap the status area for diagnostics. The toolbar also shows phone and controller battery levels when available. Android notifications let you return to games running on another device.

=== "Desktop"

    The [desktop app](desktop.md#games) uses GStreamer and SDL2. Choose Auto, H.264, HEVC, HEVC 4:4:4 or AV1 where the encoder and decoder support them. The Linux build keeps the game, controls and companion video in the same window.

    Use **Guide** or **Ctrl + Alt + Shift + M** to open the controls. Click the status area for diagnostics. Desktop alerts depend on the operating system and require the app to be running.

=== "Browser"

    The browser uses WebRTC and defaults to H.264. Click the game for mouse capture or use a gamepad. Button mapping and vibration depend on the browser. Touch controls appear on devices with a coarse primary pointer.

    Press **Ctrl + M** to show the toolbar. Click the status area for diagnostics. To rejoin from another browser, open the live card on Home.

For **5120 × 1440**, use the [native desktop HEVC path](desktop.md#ultrawide-screens) with a compatible host and decoder. Streamarr currently limits the Coordinator H.264 encoder path to 4096 pixels wide. Check the incoming resolution in diagnostics.

### Switch devices during a game

Open **Continue** on another device signed in to the same account. A game and its picture-in-picture video share a colored frame with a link icon in the middle. Select the game image, then choose **Join** to share the existing game. Both devices can send input. A third device cannot connect while both slots are occupied.

[![A single frame connects a live game on the left with its episode on the right](../assets/screenshots/previews/paired-session-800.webp)](../assets/screenshots/paired-session.jpg)

A pulsing multicolor frame marks a running game. With reduced motion enabled the frame stays still. Joining keeps the first device connected and moves sound and picture-in-picture playback to the joining device. Open **Connected devices** in the game toolbar to move sound and PiP back or disconnect the other player. Both devices must run a compatible version. The other player needs to be reachable to process a disconnect. If contact is lost, the remaining player can recover audio after about 12 seconds.

Choose **Take over** on the game card or in a supported Android or desktop notification to move the game to this device. Choose **End stream** on the card to stop the session for everyone after confirmation.

During a takeover, the original device stays connected until the new player reports its first frame. Coordinator then releases held keys, mouse buttons and controller inputs from the old device. When two devices play together, disconnecting one preserves controls still held by the other.

Coordinator fits the outgoing video to each device’s display or selected streaming resolution. It keeps the original aspect ratio and leaves the game and virtual monitor at their existing resolution. For example, a 5120 × 1440 game fits a 1920 × 1080 screen as 1920 × 540 with bars above and below. Moving back to a larger display can recover detail up to the source resolution and codec limit.

On desktop, use **Ctrl + Alt + Shift + Q** to choose whether to disconnect or end the session. In a browser, use **Disconnect** or navigate back within Streamarr. Closing the browser tab bypasses the dialog. **End session** stops the game for everyone connected.

Android can also end your own session from the notification. Check which devices are still connected first.

| What you want to keep | What happens when you switch |
| --- | --- |
| Running game | Join the live session. Choose **Disconnect** → **Keep active** before you leave. Wait for the player to close, then open the live card on the next device. Save in the game before ending a session. |
| Episode, movie or song | All three players can restore the current item, playback position and pause state. Music resumes with the current song only. |
| Video size and position | Saved with the selected control layout. Use the same synced profile on both devices. |
| Audio mix | The session restores the game and video or music levels when the server supports them. System volume stays local. |
| Audio and subtitles | Android and native desktop players match available tracks by language. The receiving player keeps its default when a language is unavailable. |

The device playing audio reports progress every 2.5 seconds and when you pause, resume or seek. When switching devices, Streamarr estimates the current position from the age of the last report if it is at most 12 seconds old. Paused media and sessions left with **Keep active** resume at the saved position. Buffering and network delays can affect accuracy. The server keeps the playback information for the configured game session timeout and removes it when the session is released.

### Android push notifications

When a game runs on another device, the Android notification can take you back to it. The game notification is separate from system media controls. If the phone is your only connected game client, the persistent game notification can stay hidden. Check [the Android guide](android.md) for notification permissions and build differences.

## Controls during a session

On supported hardware, choose up to **120 FPS** in the game stream settings. The status area shows the current frame rate, latency and bitrate. A high refresh rate display, a fast decoder and enough bandwidth help maintain the target.

[![A Pixel showing the touch gamepad and a 120 FPS game stream](../assets/screenshots/previews/rdr-android-touch-800.webp)](../assets/screenshots/rdr-android-touch.jpg)

Tap the gamepad icon to hide the touch controls. Choose **Media** to play a movie, episode or music. The media controls dock below the main toolbar. Use them to seek, change episodes or skip marked segments. When a series continues, the next episode starts automatically.

Drag the companion video to move it. Use the layout editor to resize it, and lock the layout to keep it in place. Android and desktop can also select available audio and subtitle tracks and lower game volume during dialogue.

[![An episode plays over the game with the touch controls hidden](../assets/screenshots/previews/rdr-android-pip-800.webp)](../assets/screenshots/rdr-android-pip.jpg)

In a desktop browser, click the video to capture the mouse. **Lock Mouse** captures relative movement and **Esc** releases it. **Fullscreen** changes the local view. **Match resolution** asks the host to resize the stream and can briefly interrupt the picture.

On Android, tap an uncovered area of the game or press the controller's **Guide** button to show the toolbar. Tap the battery, clock, duration, FPS or ping to toggle diagnostics. **Media** opens the picker. The video controls appear below the toolbar during playback. Use the layout editor to resize the video. The video moves below the toolbar while it is open and returns to its saved position when it closes. Double-tap the video to pause or resume. Swipe vertically in its right quarter to adjust video volume. Drag from the middle to move it. Locking the Android toolbar also locks the video position. Double-tap and volume gestures still work.

Open the sliders icon and expand **Game toolbar** to choose which details and shortcuts to show on this device. The status button opens diagnostics with the stream quality rating. Android and browser diagnostics include average FPS and received game video data for the current connection. Data totals exclude audio, the companion video and network overhead.

Android offers two optional limits under **Save energy**. Battery Saver, severe thermal stress or a battery level of 20% or less while unplugged can limit the game to 30 FPS and 8 Mbit/s. A separate slider limits game bitrate on cellular networks. Both are off by default. When conditions change, the player restores your configured limits.

Use **Media** for video or music and **Volume** to balance game and media audio.

At 60 FPS the automatic bitrate starts at 10 Mbit/s for 720p, 20 Mbit/s for 1080p and 40 Mbit/s for 1440p. A manual target overrides this calculation. Leave adaptive quality enabled for an unstable connection. The client can lower the bitrate during packet loss and gradually restore it when the stream recovers. Live changes require a compatible host encoder.

??? info "How bitrate recovery works"
    Above 60 FPS, the native player can lower the frame rate when the decoder falls behind. If the connection is healthy, it keeps the bitrate so movement stays clear. It checks decoding time before raising the frame rate again.

    Two consecutive samples with at least 2% packet loss or one with at least 10% trigger a reduction. The client waits two samples before cutting again. A healthy sample has less than 0.5% loss and advancing frames when frame counts are available.

    Below 75% of the target, six healthy samples restore a quarter of the gap. Closer to the target, 12 healthy samples increase the bitrate by 5% of the configured target.

### Controller and touch input

With the Android on-screen gamepad enabled, game vibration effects play through the phone. Open **Customize touch controls** to toggle **Phone vibration** or adjust its strength. A connected gamepad takes priority. Both use the same vibration setting.

When you switch apps on Android, the system picture-in-picture window shows the playing episode or movie on its own. If the video is paused or no video is open, it shows the game without controls or toolbars. Both virtual sticks return to neutral when you switch apps, even if you locked them. Return to Streamarr to restore your layout. Android must allow picture-in-picture for Streamarr.

On Android the controls can reach both edges of the screen, including the camera side. Increase the horizontal inset in the layout settings if the camera covers a button. In the native desktop window, **Guide** opens the control panel. Use either stick or the D-pad to navigate, **A** to select and **B** to go back. Press **Guide** again to return to the game. In browsers that reserve **Guide**, use **Ctrl+M** to toggle the toolbar.

In a browser, focus the stream and press a controller button. If the right stick moves the camera and also activates a shoulder button, check whether a controller remapper is running. Streamarr sends stick movements, shoulder buttons and analog trigger pressure separately. The [desktop app](desktop.md#gamepads) uses SDL2 for controller input.

On a touchscreen with a coarse primary pointer, open the stream toolbar to show or hide the on-screen gamepad. A connected controller takes priority and hides the touch controls. You can steer with both thumbs and hold a shoulder button or trigger at the same time. Switching away from the stream releases held controls.

### Per-game layouts

Open the touch control settings and switch from the default layout to the current game. Move the D-pad and face buttons as groups, resize controls or set the stick lock threshold. Save the layout to reuse it when the game starts. Signed-in users can sync these profiles across clients. Changing an individual game layout leaves the default intact.

## Gaming settings

Use **Settings → Cloud Gaming** for video and network preferences, input settings and **Broadcast and session**. The options vary by client. Change the device defaults there, then use a game-specific profile for exceptions. [Desktop shortcuts](desktop.md#in-game-shortcuts) include **Ctrl + Alt + Shift + M** to switch between the toolbar and the captured mouse.

## Availability and limits

Treat game video as SDR. Choosing 120 FPS, HEVC or AV1 does not enable HDR. The [video player](streaming.md#hdr-playback) has separate HDR support.

On desktop, closing the game window opens the same choice as going back. Choose **Keep active** to return later, or end the session to free server resources. Save your progress before ending a game.

When the last display disconnects, the server can keep the session parked. The **Continue** card can show the remaining time. An unlimited session has no countdown. The play timer measures time with a connected player and excludes parking. Rejoin before the server deadline to continue your session.

Open the game's detail page on another device to see the live picture when your administrator allows previews. A preview has no audio or controls. In your gaming settings, **Game detail preview frame rate** defaults to automatic, up to 30 FPS on Wi-Fi or Ethernet and 12 FPS on cellular. The library or host can set a lower limit.

!!! warning "Leaving a game running can keep it public"
    Check **When leaving the game running** before disconnecting. Use the broadcast stop action first if you want to stop publishing while the game stays open. Use **End session** to stop the game for all connected devices. Save in the game before ending it.

## Broadcast a game

Open **Settings → Cloud Gaming → Broadcast and session**. The account panel shows the integration available on your server. To start from the game, use the broadcast icon on the toolbar. When configured, you can choose **Yes**, **No** or **Ask every time** for automatic start. You can also open chat automatically and adjust how long messages stay visible.

### Twitch

Choose **Connect with Twitch** and follow the authorization prompt. An administrator may need to [set the public client ID](../administration/game-streaming.md#twitch-account-linking). If the account panel offers a stream key, it supports broadcasting without the linked account features. Keep the key private.

A linked account can update the title, category and tags. Review the settings before going live. The category needs a matching game. Metadata changes can remain after you stop.

Select **Go live** to send game video and game audio from the server. **Sending** confirms an upload. Check the linked channel’s live status to confirm publication. Companion video, local chat and touch controls stay on your own screen.

### ContentCreatorr

On a server configured for ContentCreatorr, Streamarr supplies the game input. The studio controls the public program and destinations. Stopping this input can leave a fallback program on air. Check the destination if you need to stop publication completely.

### Facecam and microphone { #facecam-and-microphone-with-contentcreatorr }

During a ContentCreatorr broadcast, select the camera or microphone in the broadcast bar and grant permission on this device. Both inputs start off. Use the same buttons to stop sharing. On desktop, select devices and use **Test locally** under **Settings → Cloud Gaming → Broadcast and session → Camera and microphone**.

The preview shows your local camera crop. The studio scene controls placement on the public output. Camera and microphone can also appear in recordings and clips. Check the sharing indicator when you return to the game.

Use **Remove facecam background** in the ContentCreatorr panel for the next camera activation. The studio receives the original crop and removes the background on the server. The local preview still shows the background. Keep sensitive items out of view because segmentation can miss details.
