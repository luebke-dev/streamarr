---
description: Install Streamarr through HACS, connect your own devices to Home Assistant and use playback or game status in automations.
---

# Home Assistant

Pause a movie from your dashboard, continue it on another screen or dim the lights when playback starts. The [Streamarr integration](https://github.com/luebke-dev/streamarr-home-assistant) adds a media player for each device signed in to your account. You can check active and parked games, start a game remotely and end a specific session. Home Assistant uses the same REST API (`/api`) and secure WebSocket (`/api/ws`) as the Streamarr apps. The server checks the permissions of your connection on every request. It works with MCP disabled and requires no Streamarr Link account.

## Install with HACS

Update your Streamarr server first. Version 0.2.0 of the integration uses **Settings → Integrations**, available in Streamarr 2026.12.0-beta.5 and later. If you’re staying on Streamarr 2026.12.0-beta.4, use [version 0.1.0](https://github.com/luebke-dev/streamarr-home-assistant/tree/1787a966cff38fd13a26335b78e9970038d433e3) with a personal MCP key. To install that version manually, copy its `custom_components/streamarr` folder into Home Assistant’s `custom_components` directory and restart Home Assistant.

You need Home Assistant 2026.10 or later and [HACS](https://www.hacs.xyz/). Home Assistant must be able to reach your Streamarr server over HTTPS. Both can stay on your local network.

[Install via HACS :material-open-in-new:](https://my.home-assistant.io/redirect/hacs_repository/?owner=luebke-dev&repository=streamarr-home-assistant&category=integration){ .md-button .md-button--primary }

1. Open the link, choose your Home Assistant instance and download **Streamarr**. My Home Assistant may call the store **Marketplace**.
2. Restart Home Assistant after the download.
3. Open **Settings → Devices & services → Add integration** and search for **Streamarr**.

??? tip "Add the repository manually"
    In HACS, open **⋮ → Custom repositories**. Paste `https://github.com/luebke-dev/streamarr-home-assistant`, choose **Integration** and select **Add**. Find **Streamarr** in HACS and download it, then continue with step 2.

## Connect your account

1. Enter the HTTPS address configured as your Streamarr server address, such as `https://media.example.org`. Leave **Personal API key** empty. Home Assistant and the browser must both be able to reach this address.
2. Select **Open Streamarr**. Sign in with your local username or email and password, or use your server’s OIDC provider. Your password stays with Streamarr or your identity provider.
3. Check that the code in the browser matches the one in Home Assistant. If you use another device, open **Settings → Integrations → Enter Home Assistant code** in Streamarr. Codes expire after ten minutes.
4. Choose the permissions and allow access. Return to Home Assistant and submit the form to finish. You can connect one account per server.

| Permission | What it enables |
| --- | --- |
| **Catalog** and **Activity** (required) | Search your libraries and see your devices, current titles, progress, favorites and lists. |
| **Remote control** | Start local media, pause, resume, stop, seek, set volume, change tracks and hand off playback between supported players. |
| **Game status** | See your active and parked games, with the number of connected devices. |
| **Start games** | Start an installed game on your own player or resume an existing session. |
| **End games** | End a specific session on all attached devices. Unsaved progress can be lost. |

Starting or ending a game also enables **Game status**. You can grant each action separately, or keep only the sensor. These permissions grant no game screenshots, input control, downloads or administrator functions.

Home Assistant users who can access these entities may see titles and use the enabled actions. Home Assistant can store states in its history. Protect your configuration and backups.

Leave the certificate fingerprint empty for normal HTTPS verification. For a private certificate, enter the SHA-256 fingerprint of the exact server certificate from a trusted source. Use **Reconfigure** when the certificate changes.

## Browse and play

Open your target Streamarr player in Home Assistant. In its media browser, choose **Continue**, **Favourites**, **My lists** or **On the server**. Open a series to pick an episode or an album to pick a track. The available controls depend on the device and the permissions you granted.

To find a local title, open **Developer tools → Actions**, switch to YAML and replace the example entity ID with your player's ID. This search does not start playback.

```yaml
action: media_player.search_media
target:
  entity_id: media_player.living_room
data:
  search_query: "Sintel"
```

Pass a playable result's `media_content_id` and `media_content_type` to `media_player.play_media` to start it. Streamarr uses your saved position when available. Lists can contain titles without files. Playing a title from Home Assistant never requests a download.

## Cover art and music

Home Assistant fetches artwork from Streamarr and serves it through its own media player image proxy. If a song or episode has no cover, Streamarr looks for a visible parent cover. No Streamarr credential appears in an image URL.

During music playback, supported devices report the artist, album, track number, volume, shuffle, repeat and queue position. Open **Play queue** in that player's media browser to see its current order and jump to a track. The same song can appear more than once. If some entries are unavailable, the filtered list is read-only.

Use `media_player.shuffle_set` and `media_player.repeat_set` with a player that supports them. To add music, call `media_player.play_media` with a track, album or playlist from the browser and the appropriate `enqueue` value.

| Value | Result |
| --- | --- |
| `add` | Append to the end of the current queue. |
| `next` | Play after the current track. |
| `play` | Play now and keep the rest of the queue. |
| `replace` | Start a new queue. This is the default. |

To start from an idle player, choose a title normally. Queue editing becomes available when the player reports an active music queue.

## Transfer playback

While a movie, episode, song or audiobook is playing, run **Streamarr → Transfer playback**. Choose the playing device as the target of the action and the receiving device as **Destination player**. Both players must be online, belong to the same Streamarr account and allow control by the Home Assistant user running the action.

```yaml
action: streamarr.transfer_playback
target:
  entity_id: media_player.living_room
data:
  destination: media_player.bedroom
```

The original player pauses after the destination confirms playback. Music continues with the same queue and play order. For an audiobook, the receiving player opens the current chapter at the live position. Update both Streamarr apps to transfer chapters. If the transfer fails, keep both apps open and check the [device connection](devices.md#remote-control).

## Start or end a game

Choose an installed game in the media browser of an online player. You can also use **Streamarr → Start game** with the game's `media_content_id` from search. The default resolution is `auto`. For a new session you can supply a resolution supported by that device, such as `1920x1080`.

```yaml
action: streamarr.start_game
target:
  entity_id: media_player.living_room
data:
  game: "01234567-89ab-4cde-8012-3456789abcde"
  resolution: auto
```

If you already have one session for the game, Streamarr resumes it at its current resolution. If there are several, choose the session in Streamarr. Replacing a video requires **Remote control** and may prompt on the player. A sent command does not guarantee that the game has started. Check the game sensor for the result.

To close a game, open the game sensor in **Developer tools → States**. Find the intended entry in `sessions` and copy its current `session` value. Each session has a separate identifier, even when two games have the same title. Use the sensor as the target and confirm only after saving your progress.

```yaml
action: streamarr.end_game
target:
  entity_id: sensor.streamarr_game_sessions
data:
  session: "replace-with-the-current-session-value"
  confirmed: true
```

This ends that session on every connected device. The identifier is local to Home Assistant and can change when the integration reloads. Read it again if the selection expires.

## Automation ideas

Open **Settings → Automations & scenes** in Home Assistant and choose the player or sensor from your Streamarr integration. Use a [state change or numeric threshold](https://www.home-assistant.io/docs/automation/trigger/) as the trigger. Streamarr sends change notifications over a secure WebSocket. Home Assistant refreshes the affected account through the REST API and checks again every five minutes. If the socket disconnects, Home Assistant retries and checks every 30 seconds in the meantime.

| Goal | Trigger and condition | Action |
| --- | --- | --- |
| Dim the lights for a movie | The living room player changes to `playing` and its `media_content_type` attribute is `movie`. | Activate your movie lighting scene. |
| Bring up the lights during a break | The same player changes from `playing` to `paused` during a movie. | Activate a brighter scene. |
| Show when you are gaming | Use a numeric threshold on the game sensor's `active` attribute. Set **Above** to `0`. | Turn on a desk light. |
| Turn the light off when you leave | Use the same attribute with **Below** set to `1`. | Turn off the desk light when the last player disconnects. |

The sensor value counts all sessions, including parked games with no connected devices. Its `active` and `parked` attributes count each group separately. The `sessions` attribute lists titles, status and connected device counts.

An online player with no current media reports `idle`. A disconnected player reports `unavailable`. Use a specific transition such as `playing` to `paused` if a lost connection should leave the lights unchanged.

## Change or remove access

Open **Settings → Integrations** in Streamarr to check the granted permissions and last use. Disconnect an installation to stop access. In Home Assistant, choose **Reconfigure** to reconnect the same account with new permissions. Removing the Home Assistant entry also asks Streamarr to revoke the connection. If the server was offline, check the list in Streamarr.

For a manual connection, create a personal **API** key with **Activity** under **Settings → Integrations → +**. Enter the key in Home Assistant instead of opening the browser flow. Revoke manual keys separately in Streamarr.

### Upgrading from an MCP key

Update Streamarr first. Reauthenticate the existing Home Assistant entry and leave the key field empty to use browser sign-in. Existing entities keep their IDs. After checking the new connection, revoke the old MCP key in Streamarr if it belonged only to Home Assistant. Other MCP clients can keep their own keys.
