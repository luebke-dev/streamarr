---
description: Manage signed-in devices, control playback remotely, cast to another screen and download media for offline use in Streamarr.
---

# Devices, casting and offline playback

Open **Settings → My Devices**. Choose a device to see its details and the last time it contacted the server. Select **Rename** to give it a recognizable name, such as “Living room”. To add a device, [sign in on it](account.md#sign-in-with-a-qr-code).

**Remove Device** revokes that device’s access. Removing your current device signs you out. If you only want to stop sending playback to a different screen, disconnect the remote target instead.

## Remote control

Open the **remote icon** in the top toolbar. You can select a known online Streamarr device while the server is still looking for Chromecast, AirPlay and DLNA targets. A small spinner indicates that discovery is in progress. Reopening the menu within 30 seconds uses the most recent discovery results. The menu shows which device is selected and what it is playing.

The mini player shows the selected device, current title and progress. Tap the cover to open the full player. The available controls depend on the receiving device. You can play, pause, skip, seek or change volume when supported. For a video, use the ten-second jump buttons. To display a message on a compatible Streamarr device, use the full player's options menu.

- **Play** on a detail page starts playback on the selected device.
- **Continue here** picks up a movie, episode or song on this device. Music keeps the queue when the source provides it. The original player waits for playback to advance on the destination before pausing.
- **Disconnect** returns the player to your local queue and leaves the other device playing. You can also select your own device in the menu.
- **Stop** ends playback on the selected device.

After a network interruption or server restart, the mini player may briefly show **Session details unavailable**. Keep the receiving app open. The controls return when both devices reconnect. Check the displayed position before trying a command again.

!!! tip "No targets found?"
    Open Streamarr on another device — it appears in the list as soon as it is connected. Cast targets are discovered by the *server* on its network, so the server must be able to reach your Chromecast/TV; your administrator can also register cast targets manually.

You can also [connect your players to Home Assistant](home-assistant.md) to control playback from a dashboard or use player states in automations.

## Notifications

The web app has a bell in the toolbar for recent notifications. Android and the desktop app use system notifications. Check the operating system's notification settings if alerts are missing.

On [Android](android.md), media controls can also show playback from another device on your account. Game sessions use separate notifications. Opening an old reminder does not restart an ended game.

## Offline downloads

1. In the Android or desktop app, open the detail page for a movie, an individual episode, a song or a supported book. You can also [save an album or music playlist](music.md#save-an-album-or-playlist). Select the download icon. A missing action can mean your account lacks [offline access](membership.md) or the client cannot store a copy.
2. Keep the app connected until the copy is **Ready**. Open **Settings → My Devices**, expand this device and check **Offline sync** for progress or errors.
3. For video, use the usual play button. The player prefers a ready local copy even when the network is available. Use the same server, account and device.

Open your saved music to listen offline or choose **Read** on a saved book. The desktop app can open offline songs and books up to 192 MiB each. This limit does not apply to videos.

Downloaded movies and episodes remember your position offline. Reopen the app with a connection to sync your progress. If you also watched on another device, the most recent viewing time decides where playback resumes.

**Queued** means the request is waiting. **Downloading** shows transfer progress. For a **Failed** item, check the error, free space and connection before retrying. Check the expiry if an earlier copy no longer plays.

### Automatically download the next episode on Android

Open **Settings → Playback** and enable **Download upcoming episodes on unmetered Wi-Fi**. The switch is off by default and is specific to the current account, server and device. It appears when the account can download media.

After 15 seconds on an episode, the app checks for the next one and skips files already on the device. Transfers use unmetered Wi-Fi. Switching to mobile data does not move the transfer to that connection. Choose how many episodes to keep ahead (1, 2, 3 or 5) and a storage budget (2, 5, 10, 20 or 50 GB). The defaults are one episode and 10 GB. Automatic transfers require a known file size and leave at least 1 GB free. Existing offline copies count towards the budget. Server limits still apply.

Optionally enable automatic cleanup to remove automatically downloaded episodes after playback ends. Manual downloads are excluded from cleanup.
