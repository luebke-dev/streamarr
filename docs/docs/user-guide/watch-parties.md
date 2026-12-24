---
description: Watch in sync, share a game across devices, or set up local multiplayer and split screen on one or more displays.
---

# Parties

Open **Parties** from the toolbar. Pick the option that matches where everyone is playing.

| Who is playing? | Choose | What you need |
| --- | --- | --- |
| Friends watching or playing on separate devices | **Parties** or **Create** | One eligible account per person |
| People at one device playing a game with built-in couch multiplayer | **Couch Play → Local multiplayer** | One game stream and two to four controllers |
| People at one device who each want their own game | **Couch Play → Split screen** | One stream and controller per player. One screen is enough |

## Find a party

The **Parties** tab shows open parties on your server. Choose **Join** for a video, **Watch** for a game or **Rejoin** for an existing membership.

With the default settings, anyone signed in can find parties for titles they can access. When an administrator enables [Friends](friends.md), the list shows your own parties, parties hosted by accepted friends and parties you have already joined.

To invite someone outside your friends list, share the eight-character party code. They can enter it under **Parties** and choose **Join**. The server still checks library permissions and age limits. The code lasts for the life of the party.

## Watch a video

1. Open **Parties → Create**. Enter a name if you like.
2. Keep **Allow others to control** off to manage playback yourself. Turn it on to let members play, pause, seek and start another title.
3. Choose **Create party**. When you create a party in the video player, the current movie or episode is already selected. From the library, play a video when you are ready.
4. Copy the code to invite someone with an account on your server.

Each viewer streams the video with their own [playback settings](streaming.md).

## Play a game together

1. Open **Parties → Create**, choose a controller mode and select **Create party**. Invite the other players. The host can allow members to control playback.
2. With playback control, browse **Games** as usual. Open a [game](games.md), press **Play** and choose a resolution. Other eligible party members join the same game as spectators. People arriving later can select **Watch**.
3. Use **Take controller** in the game toolbar to play. Use **Release** to give up your controller and keep watching.

**One shared controller** works with single-player games. The person starting the game controls it first. Any eligible spectator can take over directly. The current player can also pass control to someone in the party. Only one person controls the game at a time.

**Multiple controllers** keeps player 1 with the person who started the game. Others can claim a free controller from 2 to 4. Select local multiplayer inside the game. The game decides how many players it supports and how to divide the picture.

Everyone sees the entire game screen, including menus, and hears the game audio. You use the game owner's saves. Guests can use a controller or the touch gamepad. Keyboard, mouse, clipboard and broadcast controls stay private. Launchers cannot be shared.

**Leave game** frees your controller. You stay in the party and can watch again later. Ending the game returns the party to the lobby.

## Couch Play on one device

Open **Parties → Couch Play** outside an online party. Choose a mode and two to four players. Players can use physical controllers or [their phones](#use-a-phone-as-a-controller).

### Local multiplayer

Select **Local multiplayer → Browse games**. Open a game in your library and press **Play**. Choose the game's own local co-op, versus or split-screen mode. One server session handles everyone.

### Split screen

Select **Split screen**. Each player gets a separate game instance. For each additional player, choose a profile and decide whether to use **Same game as player 1**.

- **Guest** uses a temporary profile with the host's game permissions. Saves disappear when the session ends. Games may require a separate store login or license.
- **Own account** uses the other player's saves. On their signed-in device, open **Parties → Couch Play → Connect with a code**. Enter the code shown for their seat within three minutes. Review the game, screen and player number, then approve. Everyone at the display can see the game. The player can end their own session from their device.

Choose **Side by side**, **Stacked** or **Automatic**. Three or four players can also choose **Grid**. Select **Browse games**, then **Play** on the first game. A bar above the library shows whose turn it is. Choose games the same way for anyone playing a different title. The screens start once all choices are in. To switch controllers, select the controller on a player's card and press a button on the desired pad. Each seat has a separate volume control.

Split screen uses two to four simultaneous WebRTC streams. A guest uses one of your account's game slots. For example, you and three guests need four slots on your account. If each player uses their own account, each needs one free slot. To play together in a network game, use the game's LAN or online lobby.

### Use a phone as a controller

1. Start a Couch Play game. The host opens **Connect a phone** in the game toolbar. The same QR code works for everyone, even when each player runs a different game on a split screen.
2. Open **Use phone as controller** on the mobile sign-in screen, even on a fresh install. If you are signed in, tap the QR icon next to your name in **Settings** or open **Parties → Couch Play → Use phone as controller**. You can also scan with the phone's camera and choose the browser or **Open in Streamarr**.
3. Check the server address, enter a name and choose **Join**. You need HTTPS access to the host. A guest can join without a Streamarr account, a configured server or Streamarr Link.
4. Show the host the four-digit number on your phone. The host checks the name and number and selects a free player slot, for example **P2**, or declines the request. Each phone needs its own approval.

When you are signed in to the host's server, the app can use your saved layout. For another server the name starts blank and layout edits last for this connection. The app keeps your existing server and account settings.

Keep the code open while people join. It expires after five minutes. Requests expire after 90 seconds or when the code closes, whichever comes first. Closing the code leaves approved controllers connected.

You can also connect a USB or Bluetooth controller to the phone or browser device. After approval, press a button so the browser can detect it. The Android app also recognizes controllers connected before joining. The first controller and the touch layout share the approved player slot. Unplugging the controller leaves touch controls available. To play from another device, request a separate slot.

Use **Customize controller** to move controls, adjust stick behavior or set gamepad shortcuts. Guest changes last for this connection. The phone sends gamepad input only. Video and sound stay on the main display. The code grants no access to the library, keyboard, mouse or clipboard.

Choose **Disconnect** on the phone or beside its player number on the display to release the controls. Scan the current code and ask to join again to reconnect. If the last display disconnects, phone controllers disconnect too.

### Multiple monitors on Linux

In the Linux desktop app under Wayland, start **Split screen**. Player 1 stays in the main window, which also holds the controls for all players.

- With four players, open **Layout → 2 + 2 on two monitors** and choose the second display. Players 1 and 2 stay together. Players 3 and 4 share the other monitor.
- To place players individually, use the monitor icon on a player's card. You can group three players on one monitor or give each player their own. **Automatic** chooses the split for each monitor using its orientation.
- Select **All in the main window** to regroup. Closing a secondary window or disconnecting that monitor also brings its players back to the main window.

Changing monitors keeps the games, streams, controllers and volume settings in place.

## Manage a party

Open **Parties** to see members and your invitation code. The host can remove a member. **Leave Party** disconnects you. **End Party** closes the party for everyone and removes guest access to the game. Parties expire after 24 hours. An administrator can also end a party from the admin area.
