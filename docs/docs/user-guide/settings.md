---
description: Adjust your Streamarr profile, preferred languages, playback defaults and account preferences.
---

# Your settings

Select your initials or profile picture in the toolbar to open **Settings**. You can also go to `/settings`. The settings for the whole server are in [Administration](../administration/overview.md).

Under **My account**, choose [Viewing History](history.md) to return to a previous session. You can also open your membership and administration from here if your account has access. Friends and invitations appear when your server enables them. Scroll to the bottom of the settings menu to log out.

## Profile and security

- **Profile** shows your name, email, optional username, account status and user ID. Select **Update Profile** to save changes.
- To set a **Profile picture**, select **Choose picture** and pick a JPG, PNG or WebP up to 10 MB. Check the square crop and select **Update Profile**. Only a thumbnail is sent to the server. Friends and administrators can see it next to your name. To return to your initials, choose **Remove** and save again.
- **Security** includes password controls for local accounts. For single sign-on, manage the password with the identity provider.
- Use the QR scanner next to your name to [approve a login](account.md#sign-in-with-a-qr-code) on a server registered with Streamarr Link.
- **My Devices** lets you review active devices and remove access.
- **Integrations** lists your [Home Assistant](home-assistant.md) and [MCP](../administration/mcp.md) connections. Review permissions and last use, disconnect an app or select **+** to create a personal key.

## My permissions

Open **Settings → Profile → My permissions** to see your age limit, library access, party permissions and their sources. Expand a library to check its schedule, remaining time and when a budget resets. Expand **Games** to see the platforms you can use. If a game has several versions, you can select an allowed version on its detail page. Only a server administrator can [change these rules](../administration/user-management.md#parental-control).

If the Play button says **Request access**, select it once. It shows **Requested** while an administrator reviews it. After approval, choose **Play once** within 30 minutes. Pausing keeps the same playback open. Ending it uses the approval.

If you have five minutes or less left, the library in your profile can offer **Request more time** or **Request a time window**. Extra minutes cover any title you can play in that library. A time window changes the allowed hours. Your administrator decides which requests are available.

## Home and libraries

Choose **Home** or a library to [manage its sections](dashboard.md#customise-a-page). Save each page separately. Your choices follow your account across devices.

## Appearance

On desktop and larger screens, switch on **Couch mode** for bigger text, posters and controls. The app or browser remembers this setting on the current device. Controller navigation and [video shortcuts](streaming.md#gamepad-shortcuts) work at either size.

Open **Settings → Appearance** to change the colors for your account. Choose a color scheme or use the palette icons to adjust **Primary**, **Secondary** and **Accent**. You can also enter a hex color such as `#29D3BB`.

Under **Library colors**, choose a color for movies, shows, music, games, books and audiobooks. These colors identify libraries in [Statistics](history.md#statistics), search and the administration dashboard. If a poster is missing or fails to load, its placeholder uses the same library color on the home page and in the library.

Changing the color scheme keeps your library colors. Use **Reset** in this section to restore just the library colors.

The preview changes as you edit. Select **Save** to use your colors on the web, desktop and Android. Select **Cancel** or leave the page to discard the preview. To follow the server theme again, choose **Server default** and save.

## Languages

Under **Settings → Languages**, choose the interface language independently of your audio and subtitle preferences. Those lists include additional languages.

| Preference | Effect |
| --- | --- |
| Interface language | Choose **English** or **Deutsch** for menus and labels. |
| Preferred audio languages | Use the arrows to put your first choice at the top. Streamarr uses your preferences when choosing a track and ranking releases for downloads. |
| Preferred subtitle language | Preselects a matching subtitle track when one is available. |

You can also select a different track for the current video in the [player](streaming.md#player-controls).

## Playback

Set **Skip Intro** and **Skip Credits** separately. The credits setting covers series outros and movie credits. If you see **Currently different for series and movies**, the old preferences differ. Choosing a value applies it to both.

| Mode | When the player reaches a marked section |
| --- | --- |
| **Show skip button** | You choose whether to skip. |
| **Skip automatically** | The player skips the marked section. |
| **Disabled** | Playback continues without a skip button. |

The controls need timing markers for the video. A missing marker can explain why a particular episode plays through.

Under **[Music playback](music.md#music-playback-settings)**, adjust preloading, crossfade, volume normalization and autoplay.

On Android, accounts with offline access can also [prepare upcoming episodes](devices.md#automatically-download-the-next-episode-on-android) here.

## Cloud Gaming

Open **Settings → Cloud Gaming**. Expand any row to change its values. Available controls depend on your device.

- **Streaming on this device** shows the current video and audio settings. In **Video and connection**, choose a resolution, frame rate and bitrate. Android and desktop can use different profiles for different networks.
- **Controls** includes the keyboard layout, mouse speed (0.1× to 3×), controller deadzone (0–50%) and D-pad mapping for retro games. Touch devices also offer a default on-screen layout. On desktop, you can reassign shortcuts here.
- **Broadcast and session** contains your broadcast preferences and, on desktop, the camera and microphone selection. On Android and in the browser you can also set how long a disconnected session stays active.

See [Games](games.md) for playing and switching devices.

## Server connection

On desktop, use **Server Connection** to change the server URL and reconnect. Verify the new address first. Accounts and offline items belong to the server you used when you signed in.
