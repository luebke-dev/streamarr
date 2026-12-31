---
description: Play local files or download missing titles with Smart Play. Learn about direct play, transcoding, subtitles, chapters and playback controls in Streamarr.
---

# Streaming and playback

Open a [movie](movies.md) or an [episode](shows.md) and choose **Watch**. On a device with a ready [offline copy](devices.md#offline-downloads), the same button can play it locally.

## Smart Play

A poster or a search result tells you the server knows the title. **Smart Play** checks whether it has something it can play.

| State | What to do |
| --- | --- |
| A file is available | Wait for the player to open. |
| A download is active | Leave the waiting screen open to start playback after import. A completed transfer still needs to be matched to the title. |
| The file is missing | If your account has instant download access, the server can search its configured indexers and send a suitable release to a downloader. |
| A request or notification is offered | Follow the prompt. A request may need approval. Following a title for notifications only alerts you when it becomes available. |
| No matching release or a playback error | Retry, choose a release if you have permission, or report the title to your administrator. |

Administrators can trace the decision in [Acquisition](../administration/acquisition.md) and check [downloaders](../administration/downloaders.md). Streamarr provides no media or indexer accounts.

## Direct play or transcode

The server considers the file, the tracks you choose and the formats the client reports. **Direct play** keeps the original file. **Direct stream** can change the container without encoding the video again. **Transcoding** converts incompatible tracks when the server supports it. Seeking beyond the buffered range can take longer during conversion.

If only one combination fails, try another audio or subtitle track. Administrators can check the active playback on the [dashboard](../administration/dashboard.md).

### HDR playback

A compatible player and display can show HDR when the original video plays directly. Streamarr keeps the original colors when it copies the video track. When it re-encodes video for playback, it maps PQ, HLG and Dolby Vision Profile 5 to SDR. A 10-bit file alone does not trigger conversion.

The embedded Linux desktop player tone-maps HDR to SDR. If a film looks washed out, check the selected file and ask an administrator to inspect [how the server is playing it](../administration/dashboard.md#active-playbacks). [Game streaming](games.md#availability-and-limits) uses a separate video path.

## Player controls

[![Sintel playing with pause and ten-second jumps in the center and chapter markers on the timeline](../assets/screenshots/previews/player-800.webp)](../assets/screenshots/player.jpg)

In the browser and the [desktop app](desktop.md#playing-media), move the pointer or tap the video to show the controls. Play, pause and ten-second jumps sit in the center. The header shows the title and clock. Hover over the clock for the estimated end time. Episodes also show the series, season and episode. [Android](android.md) has its own native player.

- Use the center buttons to control playback, or use [gamepad shortcuts](#gamepad-shortcuts). On a phone, use the hardware volume buttons.
- Use the previous and next buttons to move through a series or playlist. An unavailable direction can appear disabled.
- Select a time on the progress bar or drag to seek. Hover for the target time and a thumbnail when available.
- Choose **Fullscreen** to fill the screen. Use **Transfer playback** to continue on another signed-in device outside a [party](watch-parties.md).
- In a browser, use the heart to save a favorite. Smaller screens group actions such as [Identify Song](music.md#whats-that-song) and **Report Problem** in the **⋮** menu.
- In a browser, **Mini player** keeps the video in Streamarr as you browse outside a party. **Picture-in-Picture** opens a floating window in compatible browsers.
- On desktop, use the lock to prevent accidental input. Press **B** on your controller or **Esc** on your keyboard to unlock the controls.

### Quality

Open **Quality** to check the current file. Other local files can appear as **Downloaded**. **Transcode** offers server-generated versions. A release marked **Download required** needs a file before you can play it. Choices depend on the title and your server.

### Audio tracks & subtitles

Choose a language or commentary under **Audio Track**. Switching tracks can briefly restart playback. Select a track under **Subtitles**, or choose **Off**. Your [playback settings](settings.md#playback) control defaults.

### Skip intro, outro & credits

The web player shows intros in gold and outros in purple. A separate credits marker appears in teal. White ticks show where each new chapter starts.

Hover over the timeline to preview another scene while the film keeps playing. During a marked intro, select **Skip Intro** to jump to the end of the opening sequence.

[![Skip Intro beside the timeline with a thumbnail preview of chapter three](../assets/screenshots/previews/player-intro-800.webp)](../assets/screenshots/player-intro.jpg)

The **Skip Credits** button covers both outros and closing credits. In [Playback settings](settings.md#playback), choose whether to see a button, skip automatically or play through each type of segment.

[![Skip Credits during the purple outro segment of Sintel](../assets/screenshots/previews/player-outro-800.webp)](../assets/screenshots/player-outro.jpg)

*Sintel* © copyright Blender Foundation | [durian.blender.org](https://durian.blender.org/sharing/) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) · [Screenshot credits](../assets/screenshots/credits.md#web-player)

## Next episode & playlists

For episodes, the previous/next buttons walk through the show, and when an episode ends the next one starts automatically. Playing from a playlist works the same way, following the playlist order.

## Gamepad shortcuts

Focus the browser tab or desktop window. Press **A** to pause or resume, even with the controls hidden. The legend shows the available shortcuts and fades after three seconds. You can use them at either interface size.

[![Controller legend over a paused episode showing LT for Previous Episode and RT for Next Episode](../assets/screenshots/previews/player-gamepad-800.webp)](../assets/screenshots/player-gamepad.jpg)

The table uses Xbox button names. To browse the on-screen controls, press **Menu**. Press **B** to return to the shortcuts.

| Button | During playback |
| --- | --- |
| **A** | Play or pause, even when the controls are hidden. |
| **B** | Cancel a preview, close a menu, leave fullscreen or go back. |
| **X** | Choose audio and subtitles. Move up or down between fields and left or right to change the value. |
| **Y** | Pick a chapter or a time interval if the video has no chapters. |
| **LB / RB** | Jump back or forward ten seconds. |
| **LT** | Previous episode or playlist item, when available. |
| **RT** | Next episode or playlist item, when available. |
| D-pad or left stick, left or right | Preview a position. Hold to move farther. During preview, **LB / RB** move by one minute. Press **A** to seek or **B** to cancel. |
| Right stick, D-pad or left stick, up or down | Adjust the volume. |
| **View** | Toggle fullscreen. |
| **Menu** | Navigate the controls with the D-pad or left stick. Press **A** to select. |

Each trigger press moves one item. Release it before pressing again. The triggers stay inactive while you preview a position, browse controls or have a menu open.

## Keyboard shortcuts

| Key | Action |
|-----|--------|
| ++space++ | Play or pause. In a browser, ++k++ also works. |
| ++arrow-left++ / ++arrow-right++ | Back / forward 10 seconds |
| ++arrow-up++ / ++arrow-down++ | Volume up / down |
| ++m++ | Mute |
| ++f++ | Fullscreen |
| ++esc++ | Close the current panel. In a browser, press again to exit fullscreen. |

!!! tip
    Scrolling the mouse wheel over the player also adjusts the volume.

## Resume

Your account keeps playback progress. Open [Continue](dashboard.md#continue) on another signed-in device, or find the title in [Viewing History](history.md). A completed episode may be replaced by the next one on Home.

If the desktop player loses its connection, it can retry from the last position. Allow it to reconnect. If that fails, check server reachability and reopen the same title.

## Reporting a problem

Choose **Report Problem** in the player for a wrong file, language, picture or sound problem. Include the episode and playback time. Open **Settings → My issues** to see replies and update your report. An administrator may have enabled an [automatic search for another version](../administration/acquisition.md#handle-playback-issues). Streamarr keeps the original file.

If you see **Notify when available**, select it to get a notification at the first matching release. Open **Settings → My requests** to check the status or withdraw the alert. **Match found** means you can select the title and start playback. **Available** means a local file is ready. Watching for a match does not start a download. Favorites may download automatically according to server settings.

For a missing title, use **Request** if the library offers it. Open **Settings → My requests** to follow the request. The server chooses the release according to the current library rules. Android lets you mute **My requests** and **My issues** separately.

For a desktop app fault, use the [diagnostic report](desktop.md#reporting-a-problem).

## Watching somewhere else

- [Devices, Casting & Offline](devices.md) — cast to Chromecast, AirPlay, or DLNA devices, remote-control your other signed-in devices, and download titles for offline playback
- [Parties](watch-parties.md) — watch together in sync with friends
