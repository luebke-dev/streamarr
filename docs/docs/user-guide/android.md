---
description: Choose a Streamarr Android APK, sign in, control music from the lock screen, save video, music and books offline and join a game with touch controls or a gamepad.
search:
  boost: 1.8
---

# Android

Choose a signed APK, connect to your Streamarr server and use your phone to play media or control another screen.

## Choose an app

Open [Streamarr releases](https://github.com/luebke-dev/streamarr/releases) and expand **Assets** for the version you want. Both signed APKs run the same player and use the same application ID. Install one on your device.

| Build | How it receives session updates |
| --- | --- |
| **Firebase** | Uses Firebase Cloud Messaging on devices with Google services. The official push bridge is free when the administrator [registers the server with Link](../administration/link.md). You do not need a personal Link account. |
| **Direct** | Connects to your Streamarr server over a WebSocket. Use it without Google services. Your server must be reachable from the phone. |

Install a newer build over the existing app to preserve its data. Android requires the same signing identity and a compatible version code. Opening Streamarr in a browser on the phone uses the web player.

## Connect your phone

Streamarr requires HTTPS on Android. The app checks the server name and trusts both Android's system certificate authorities and those installed by the user. If you run a private certificate authority (CA), install its public CA certificate in the Android profile that runs Streamarr. Keep its private key off the phone. Only install CAs you trust for every HTTPS address the app contacts, including public services.

The original Beta 3 APKs on GitHub trust only system CAs. If you previously used HTTP, enter your server’s HTTPS address and sign in again. The app protects saved sessions using Android Keystore.

1. Enter the address of **your server** including `https://` and the port if required. On your phone, `localhost` points to the phone itself.
2. [Sign in](account.md) with the method offered by your server. Allow notifications when Android prompts you.
3. Open **Library** in the bottom bar for your libraries and lists. To see [Viewing History](history.md), tap your initials or picture in the toolbar. Use **Search** for a title across libraries.
4. If your server is registered with Link, use [Easy Login](account.md#sign-in-with-a-qr-code) on a second screen. On the phone, tap the QR scanner icon next to your name in **Settings** and compare the numbers before approving.

### When the library works but administration does not

Streamarr Link can keep playback working when the direct HTTPS connection fails. Administration through Link is off by default. An administrator can therefore sign in and play a movie while the dashboard returns HTTP 403.

Connect to the server's network and check that Android trusts the certificate for the server's direct HTTPS address. If you entered a Link address when signing in, use the direct address instead. To administer the server while away from home, enable [administration over Link](../administration/link.md#administration-over-link) from the local network. Then select **Check access again** on the phone.

## Control playback from Android

Tap the picture to show playback controls. Double-tap the left or right side to jump back or forward ten seconds. Swipe vertically on the left for brightness and on the right for media volume. Press and hold the picture to choose audio or subtitles.

The [player toolbar](streaming.md#player-controls) puts the heart, song recognition and problem reports together. Tap the waveform to [identify a song](music.md#whats-that-song) from the video. If your device supports **Picture-in-Picture**, tap its icon to open a floating window or return to the Android home screen while the video is playing.

A connected controller uses the same [gamepad shortcuts](streaming.md#gamepad-shortcuts) as the browser and desktop app. Press **A** to pause or resume and show the shortcut legend. **LT** and **RT** switch to the previous or next episode or playlist item when available. During a game, the controller stays with the game even if you open a video alongside it.

Open the Android notification shade to pause, resume or seek from the system media card.

!!! note "Music and audiobooks"
    Start a track and leave the app. The media card shows its title, artist, playback position and available artwork. You can pause, resume, seek or change tracks from the notification shade or lock screen. Audiobook chapters use the same controls. If you have updated the server, update the Android app as well.

When a local session ends, [remote controls](devices.md#remote-control) can reappear for playback on your other signed-in devices. Game sessions have separate notifications. Session updates register at sign-in. If the phone is missing updates, check Android's notification permission, background restrictions and connectivity to the server. Administrators can check the [push configuration](../developer-guide/android-push.md).

## Save media offline

With download permission, open a movie, an episode, a song or a supported book and choose **Save to device**. You can also [save an album or music playlist](music.md#save-an-album-or-playlist). Wait for the download to finish before disconnecting. Use the regular play button to watch a saved video.

Under **Settings → Playback**, turn on **Download upcoming episodes on unmetered Wi-Fi** to prepare the next episodes while watching. [Offline files](devices.md#offline-downloads) explains the limits and cleanup options.

## Play a game

Open an installed game and choose **Play**. Use a connected controller or the touch layout. The game toolbar opens the media controls so you can watch an episode or play music alongside the game. [Learn how to customize controls and leave a session](games.md).

[![A game with touch controls on Android](../assets/screenshots/previews/rdr-android-touch-800.webp)](../assets/screenshots/rdr-android-touch.jpg)
