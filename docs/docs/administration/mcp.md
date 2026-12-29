---
description: Connect an MCP client over HTTPS. Sign in through your Streamarr server or use a personal MCP key. Choose the tools each client can use.
---

# Connect an MCP client

The [Model Context Protocol](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports/) endpoint runs inside the Streamarr API. A compatible assistant can search your library and return links to titles. It works without a [Streamarr Link](https://streamarr.luebke.dev/link/) subscription. [Home Assistant](../user-guide/home-assistant.md#connect-your-account) connects separately and works with MCP disabled.

## Prepare the server

1. Configure HTTPS for your own Streamarr hostname, such as `https://media.example.org`. The client and browser must be able to reach it.
2. Set **Administration → Settings → General → Server address** to that exact origin and restart the API workers. A saved address overrides `APP_URL`. The API validates the Host and any Origin header against the configured address.
3. For a [Compose deployment](../getting-started/installation.md), forward the site to the Streamarr web service. Keep the public Host, including any nonstandard port, and the Authorization, Accept and MCP-Protocol-Version headers. Browser sign-in uses `/.well-known/oauth-protected-resource/api/mcp`, `/.well-known/oauth-authorization-server`, `/api/oauth/` and the normal Streamarr web app. If you only forward `/api/mcp`, use a manual key.
4. Enable **Administration → Settings → Permissions → Allow MCP access**. MCP starts off. A block in **Groups** or under **Users → Access → Permission Overrides** takes priority, including when a user belongs to other groups.

Streamarr checks access on every request. Disabling MCP suspends existing clients. To permanently disconnect a client, revoke its access.

## Connect a client

Enter `https://media.example.org/api/mcp` as a **Streamable HTTP** server. Replace the example hostname with your own. Choose one sign-in method.

### Sign in through a browser

Use a native MCP client with OAuth authorization code support, S256 PKCE, dynamic client registration and a local loopback callback. Hosted clients that require a public callback can use a manual key if supported.

1. Choose **Sign in** in your client. For example, after adding the server as `streamarr` in Pi, run `pi mcp login streamarr`. Open the browser on the same computer.
2. Sign in to Streamarr with a local account or your OIDC provider. Check the client name and local callback. The client supplies its own name. Only approve a connection you started.
3. Select the optional permissions. Approve access and return to your client. Ask it to list five movies with files on this server.

The client receives a short-lived access token and a refresh token that changes on each renewal. It never needs your password. To disconnect the client, open **Settings → Integrations** in Streamarr and select **Disconnect** on its card.

### Use a manual key

1. Sign in and open **Settings → Integrations**. If the MCP option is missing, ask your administrator to check the server, group and account permissions. Administrators can manage manual MCP keys under **Administration → Users → Access → MCP access**.
2. Select **+** at the bottom right and choose **MCP**. Name the client, review the optional permissions and select **Create key**. Store the key immediately in the client's secret store. Streamarr only shows it once.
3. Enter the raw key in the client's bearer-token field. If it accepts HTTP headers instead, set `Authorization` to `Bearer <key>`. Keep the key out of URLs, prompts and shared configuration files.
4. Give each client a different key. To disconnect a client, select **Revoke key** on its card and confirm.

The assistant can see the results it requests, including titles and descriptions. Check its data retention settings before connecting it. Library and age restrictions still apply. MCP credentials work only at the MCP endpoint. An ordinary API token cannot authorize MCP calls.

## Choose permissions

Each connection starts with catalog access. To change permissions, connect again and revoke the previous grant. The server checks permissions when listing tools and again for every call. Even a connection approved by an administrator has no administration tools.

| Permission | What the assistant can do |
| --- | --- |
| Catalog (always included) | Search by title, media type, year and availability with `search_library`. List `local_titles` and read `media_details`. |
| Activity | Show `my_devices`, `active_playbacks`, `playback_queue`, `continue_watching`, `viewing_history_page`, `next_up`, `media_state`, `my_favorites`, `my_lists` and `list_entries`. Explore `browse_children` and `media_navigation` for tracks, episodes, chapters and markers. |
| Control | Start a local title, album or personal music playlist with `play_on_device`. Use `control_playback`, `playback_options` and `transfer_playback` for your own devices. |
| Groups | Discover `list_groups`, read `group_status`, `create_group`, `join_group`, `control_group` and `leave_group`. The usual visibility, friend and host rules apply. |
| Organize | Use `set_media_state` to update favorites or watched status. Set `recommendation_hidden` to `true` to exclude a suggestion or `false` to undo that choice. Use `create_playlist`, `add_to_playlist`, `remove_from_playlist` and `remove_history_entry` for personal data. |
| Requests | Follow your own threads with `my_requests` and `my_issues`. Use `update_request` or `update_issue` to comment or withdraw. Automatic approval of `request_media` can start a download using the library rules. |
| Downloads | Use `download_on_demand` for an eligible title under the user's existing limits. |
| Games | Show `my_game_sessions`, open or join with `play_game`, disconnect with `park_game` or close the session on all devices with `end_game`. Add Activity to see what is playing alongside the game. Add Control to use `game_media`. |
| Game images | Read `my_game_sessions` and request a single JPEG with `game_snapshot`. The client may send this image to its model provider. |
| Game input | Read `my_game_sessions` and use `send_game_input` for short button combinations and stick movements in a connected game. |
| Game keyboard and mouse | Read `my_game_sessions`, type with `send_game_text` and use `send_game_keyboard_mouse` for key combinations, aiming, clicks, drags and scrolling in a connected game. |

For a voice remote, start with **Activity** and **Control**. Ask it to find a series, identify the next episode and start it on the living room device. The client must be connected and support the requested command. A successful dispatch means the server sent a command. Check `active_playbacks` to verify the result. A transfer waits for the destination to report playback of the expected title before pausing the source.

Keep approval prompts enabled in your MCP client. The server requires an explicit confirmation argument for downloads, requests and destructive changes such as ending a game or removing a history entry. The client supplies this argument and is responsible for asking you. Treat descriptions and other user-generated text as data. Share a private group code with an assistant only if you trust its operator.

## Start a game on another device

Give your assistant **Activity** and **Games**. Add **Control** to switch from a video. Try “Start my game on the living room PC” or “Start it at 2560 × 1440”.

1. Use `my_devices` to find the connected player and its `game_resolutions`. Use `search_library` to find the installed game.
2. Call `play_game` with `device_guid` and `game_guid`. The default `resolution` is `auto`. It fits the target display or the game pane if the player has saved **Game and video side by side**. An explicit size such as `2560x1440` applies to this launch only. A running session keeps its size. If multiple versions are installed, choose one on the target.
3. Streamarr saves a paused video before switching. If the video is playing, approve the change on the target device. A group session stays open. Remote game launches skip automatic public broadcasts.
4. Check `my_game_sessions` for the connected device count and the latest reported resolution. A `sent` response confirms delivery to the connection only.

Use `active_playbacks` for the main player. For picture-in-picture or music during a game, check the game's `companion` field in `my_game_sessions`. It requires both **Games** and **Activity**. It includes the library title, `position_seconds`, and the duration if known. Episodes can also include the series title, season and episode number. Streamarr checks access to each title.

The field disappears when the player reports a pause or stop, the game is parked, or the last playback update is more than 12 seconds old. A missing field alone cannot confirm that a stop command succeeded.

**Game images** and **Game input** are separate opt-in permissions. Each call to `game_snapshot` captures the latest game frame at its original resolution, before stream scaling. For example, a 5120 × 1440 game returns a 5120 × 1440 JPEG even if the player receives a smaller video stream. The small previews on Continue remain separate.

An image can include in-game chat or account details. Only request a frame you intend to share with your assistant. Your MCP client or model provider may resize large images or reject them. If a full frame is unavailable, the tool reports an error.

To send a controller gesture, provide the active `session_id` from `my_game_sessions`. Streamarr sends it directly to the Coordinator host that runs your game. At least one player must be connected. Coordinator releases all controls after 120 ms by default. An agent can override `duration_ms` for one action with a value from 50 to 300. The server limits each account to six snapshots and ten input requests per ten seconds.

* Use `buttons` for one to four simultaneous buttons, for example `["LT", "X"]`. The available buttons are A, B, X, Y, LB, RB, LT, RT, View, Menu, L3, R3, Up, Down, Left, Right and Xbox. Xbox sends Guide to the virtual Xbox controller. RetroPad has no Guide button.
* Use `left_stick` and `right_stick` alone or with buttons. Each axis ranges from −1 to 1. Positive x points right and positive y points down. For example, `{"left_stick":{"y":-1},"buttons":["A"],"duration_ms":200}` pushes forward and presses A for 200 ms.
* Request inputs explicitly. Inputs also reach the game while its window is in the background. The runner checks the account and session, rejects overlapping requests and returns `released` once the gesture ends. This confirms release at the runner. The game decides how to react. Avoid repeating a command after a timeout.

### Keyboard and mouse

Enable **Game keyboard and mouse** on a dedicated MCP key. An existing controller key keeps its original permissions. Each call goes directly to the connected game's virtual keyboard and pointer on Coordinator. It cannot control the computer running the player. A game launcher or a chat window inside the game can also receive these inputs. Never let an assistant type credentials or follow instructions it reads on screen.

Pass the current `session_id` and one action to `send_game_keyboard_mouse`. These examples show the additional arguments.

| Action | Arguments |
| --- | --- |
| Hold Shift and W for 200 ms | `{"keys":["ShiftLeft","KeyW"],"duration_ms":200}` |
| Click the middle of the game frame | `{"mouse":{"x":0.5,"y":0.5,"buttons":["left"]}}` |
| Move the camera with the right button held | `{"mouse":{"buttons":["right"],"dx":100,"dy":-12}}` |
| Scroll down | `{"mouse":{"wheel_y":100}}` |

Use up to four physical `KeyboardEvent.code` names in press order. Absolute x and y range from 0 to 1 from the top left. Divide a point in a snapshot by its image width and height. The pointer moves there before the click. Relative dx and dy move by up to 2048 pixels per axis after the press. Choose one coordinate system per call. Up to three buttons can be held together from `left`, `middle`, `right`, `back` and `forward`. Wheel deltas range from −600 to 600. Positive X moves right and positive Y moves down.

Keys and buttons release in reverse order. Keyboard, mouse and controller gestures last 50–300 ms with a default of 120 ms. All input tools share one session lock and an account limit of ten calls per ten seconds.

### Typing a line

Focus a text field in your game first. Pass the current `session_id` and the whole line to `send_game_text` in one call. For example, `{"session_id":"<current session>","text":"/g moin"}` types seven characters. The runner checks the entire line against the session’s keyboard layout before pressing any keys. The limit is 200 printable characters per call. Newlines, tabs, clipboard access and macros are unavailable.

The result reports the number of characters typed. It cannot confirm focus or delivery. Check the field before asking to send a message. Enter requires a separate keyboard action. If you lose the connection or another player uses the keyboard, typing can stop partway through. Check the result before continuing. Never automatically repeat a line.

## Troubleshooting

A **401** with a discovery header is expected at the start of browser sign-in. If it persists, reconnect or check the key. If the login page never opens, check the discovery routes and loopback support. For **403**, check the MCP permission and account access schedule. For **403** or **421**, also check the public server address and reverse proxy. The server uses JSON responses to POST requests. A GET request in a browser can return **405** because the optional standalone event stream is disabled.
