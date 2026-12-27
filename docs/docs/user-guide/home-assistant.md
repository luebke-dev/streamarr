---
description: Install Streamarr through HACS, connect your own devices to Home Assistant and use playback or game status in automations.
---

# Home Assistant

Pause a movie from your dashboard, continue it on another screen or dim the lights when playback starts. The [Streamarr integration](https://github.com/luebke-dev/streamarr-home-assistant) adds a media player for each device signed in to your account. An optional sensor distinguishes active games from parked sessions.

## Install with HACS

You need Home Assistant 2026.10 or later and [HACS](https://www.hacs.xyz/). Home Assistant must be able to reach your Streamarr server over HTTPS. Both can stay on your local network.

[Install via HACS :material-open-in-new:](https://my.home-assistant.io/redirect/hacs_repository/?owner=luebke-dev&repository=streamarr-home-assistant&category=integration){ .md-button .md-button--primary }

1. Open the link, choose your Home Assistant instance and download **Streamarr**. My Home Assistant may call the store **Marketplace**.
2. Restart Home Assistant after the download.
3. Open **Settings → Devices & services → Add integration** and search for **Streamarr**.

??? tip "Add the repository manually"
    In HACS, open **⋮ → Custom repositories**. Paste `https://github.com/luebke-dev/streamarr-home-assistant`, choose **Integration** and select **Add**. Find **Streamarr** in HACS and download it, then continue with step 2.

## Connect your account

In Streamarr, open **Settings → MCP access** and create a separate key named **Home Assistant**. If the menu is missing, ask your administrator to [enable MCP access](../administration/mcp.md#prepare-the-server) for your account.

| Permission | What it enables |
| --- | --- |
| **Activity** (required) | See your devices, current titles, playback progress, favorites and lists. Catalog access is included with every key. |
| **Remote control** | Start local media, pause, resume, stop, seek, set volume, change tracks and transfer playback between supported devices. |
| **Game sessions** | Add a sensor for your own active and parked games. |

!!! note "Choose who can see your activity"
    Home Assistant users with access to these entities can see titles and use the enabled controls. Home Assistant may store these states in its history. The integration only reads game status, but the **Game sessions** permission also allows the key itself to start and end games in Streamarr. Leave it off if you only need media players.

Copy the key when Streamarr shows it. In Home Assistant, enter your Streamarr address (for example `https://media.example.org`) or the full `/api/mcp` endpoint, paste the key and submit. Connect one account per server. You can use this integration without an AI service or a Streamarr Link subscription.

Leave the certificate fingerprint empty for normal HTTPS verification. For a private certificate, get the SHA-256 fingerprint of the server certificate from a trusted source. Enter it in the optional field and update it under **Reconfigure** when the certificate changes.

## Browse and play

Open your target Streamarr player in Home Assistant. In its media browser, choose **Continue**, **Favourites**, **My lists** or **On the server**. Open a series to pick an episode or an album to pick a track. The available controls depend on the device and the key.

To find a local title, open **Developer tools → Actions**, switch to YAML and replace the example entity ID with your player's ID. This search does not start playback.

```yaml
action: media_player.search_media
target:
  entity_id: media_player.living_room
data:
  search_query: "Sintel"
```

Pass a playable result's `media_content_id` and `media_content_type` to `media_player.play_media` to start it. Streamarr uses your saved position when available. Lists can contain titles without files. Playing a title from Home Assistant never requests a download.

## Transfer playback

While a movie, episode or song is playing, run **Streamarr → Transfer playback**. Choose the playing device as the target of the action and the receiving device as **Destination player**. Both players must be online, belong to the same Streamarr account and allow control by the Home Assistant user running the action.

```yaml
action: streamarr.transfer_playback
target:
  entity_id: media_player.living_room
data:
  destination: media_player.bedroom
```

The original player pauses after the destination confirms playback. If the transfer fails, keep both apps open and check the [device connection](devices.md#remote-control).

## Automation ideas

Open **Settings → Automations & scenes** in Home Assistant and choose the player or sensor from your Streamarr integration. Use a [state change or numeric threshold](https://www.home-assistant.io/docs/automation/trigger/) as the trigger. Streamarr checks for changes every 15 seconds, so actions may take a moment.

| Goal | Trigger and condition | Action |
| --- | --- | --- |
| Dim the lights for a movie | The living room player changes to `playing` and its `media_content_type` attribute is `movie`. | Activate your movie lighting scene. |
| Bring up the lights during a break | The same player changes from `playing` to `paused` during a movie. | Activate a brighter scene. |
| Show when you are gaming | Use a numeric threshold on the game sensor's `active` attribute. Set **Above** to `0`. | Turn on a desk light. |
| Turn the light off when you leave | Use the same attribute with **Below** set to `1`. | Turn off the desk light when the last player disconnects. |

The sensor value counts all sessions, including parked games with no connected devices. Its `active` and `parked` attributes count each group separately. The `sessions` attribute lists titles, status and connected device counts.

An online player with no current media reports `idle`. A disconnected player reports `unavailable`. Use a specific transition such as `playing` to `paused` if a lost connection should leave the lights unchanged.

## Change or remove access

Use **Reconfigure** on the Streamarr entry in Home Assistant to replace your key. To disconnect the integration, remove the entry from Home Assistant and revoke its key under **Settings → MCP access** in Streamarr.
