---
description: Manage signed-in devices, control playback remotely, cast to another screen and download media for offline use in Streamarr.
---

# Devices, casting and offline playback

Open **Settings → My Devices**. Choose a device to see its details and the last time it contacted the server. Select **Rename** to give it a recognizable name, such as “Living room”. To add a device, [sign in on it](account.md#sign-in-with-a-qr-code).

**Remove Device** revokes that device’s access. Removing your current device signs you out. If you only want to stop sending playback to a different screen, disconnect the remote target instead.

## Remote control

You can control playback on any of your other signed-in devices. Click the **remote icon** in the top toolbar to open the **Remote Control** menu. It lists:

- Your other devices that are currently connected — including what they are playing right now
- **Cast targets** on the network: Chromecast, AirPlay, and DLNA devices

Select a target and a **Casting to** entry appears at the bottom of the menu. While a target is selected, pressing **Play** on a media page — a movie, an episode, an album — starts playback *on that device* instead of locally, confirmed by a "Playback started on …" message. Click the **X** next to the target to go back to local playback.

You can also pick up a movie, episode or music track from another device on your account. Music keeps the current queue when the source provides it. The original player waits for playback to advance on the destination before pausing. If playback fails to start, you can keep watching or listening on the original device.

The menu doubles as a remote:

=== "Streamarr devices"

    - **Play/Pause**, **skip ±10 seconds**, and **Previous/Next** when the target supports a play queue
    - **Volume** slider and **mute** where the target supports it
    - **Send message** — pop up a short text message on the target's screen
    - A status line shows the current title, position, and duration

=== "Cast targets (Chromecast / AirPlay / DLNA)"

    - **Play**, **Pause**, and **Stop**
    - A status line with the transport state and position, plus a refresh button
    - The server automatically prepares the stream in a format the cast device can play

!!! tip "No targets found?"
    Open Streamarr on another device — it appears in the list as soon as it is connected. Cast targets are discovered by the *server* on its network, so the server must be able to reach your Chromecast/TV; your administrator can also register cast targets manually.

## Notifications

The web app has a bell in the toolbar for recent notifications. Android and the desktop app use system notifications. Check the operating system's notification settings if alerts are missing.

On [Android](android.md), media controls can also show playback from another device on your account. Game sessions use separate notifications. Opening an old reminder does not restart an ended game.

## Offline downloads

1. In the Android or desktop app, open the detail page for a movie, an individual episode or a supported book. Select the download icon. A missing action can mean your account lacks [offline access](membership.md) or the client cannot store a copy.
2. Keep the app connected until the copy is **Ready**. Open **Settings → My Devices**, expand this device and check **Offline sync** for progress or errors.
3. For video, use the usual play button. The player prefers a ready local copy even when the network is available. Use the same server, account and device.

**Queued** means the request is waiting. **Downloading** shows transfer progress. For a **Failed** item, check the error, free space and connection before retrying. Check the expiry if an earlier copy no longer plays.

### Automatically download the next episode on Android

Open **Settings → Playback** and enable **Download upcoming episodes on unmetered Wi-Fi**. The switch is off by default and is specific to the current account, server and device. It appears when the account can download media.

After 15 seconds on an episode, the app checks for the next one and skips files already on the device. Transfers use unmetered Wi-Fi. Switching to mobile data does not move the transfer to that connection. Choose how many episodes to keep ahead (1, 2, 3 or 5) and a storage budget (2, 5, 10, 20 or 50 GB). The defaults are one episode and 10 GB. Automatic transfers require a known file size and leave at least 1 GB free. Existing offline copies count towards the budget. Server limits still apply.

Optionally enable automatic cleanup to remove automatically downloaded episodes after playback ends. Manual downloads are excluded from cleanup.
