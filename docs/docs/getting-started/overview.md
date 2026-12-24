---
description: Choose a Streamarr server or client, see which services you need for your files, and decide whether to add gaming or downloads.
---

# Choose your setup

## Someone else runs the server

Ask for the **server address** and either an account or an invitation. Open the address in a browser or enter it in an app. A Streamarr Link account is optional for the administrator. It is separate from the account you use to watch or play.

The user guide explains [how to sign in](../user-guide/account.md) and [where to find your library](../user-guide/dashboard.md).

## Run your own server

Check the [hardware guide](hardware.md) if you are choosing a server. Start with the [guided Linux installation](installation.md) and [one local file](quick-start.md). The base installation includes the web interface, API, database and background services. Supply your own files and any third-party accounts. You can add services later.

| I want to… | What to set up |
| --- | --- |
| Watch a movie or episode | Enable **Movies** or **Shows**, scan the corresponding folder and open a compatible file. Add [transcoding](../administration/transcoding.md) for clients that need it. |
| Listen to music | Scan tagged audio files under **Music**. [Album and artist tags](../administration/libraries.md#music) help keep tracks together. |
| Read or listen to a book | Enable **Books** and follow [Books and audiobooks](../administration/libraries.md#books-and-audiobooks). |
| Play a game | Enable **Games**, start [Coordinator](../administration/game-streaming.md) and configure a runner for your game. |
| Find missing media | Configure your [indexers](../administration/indexers.md), [downloaders](../administration/downloaders.md) and [acquisition rules](../administration/acquisition.md). |
| Connect from outside home | Use [Streamarr Link](../administration/link.md) or an HTTPS reverse proxy. |
| Share the server | Set [permissions](../administration/user-management.md), invite users and optionally start a [watch party](../user-guide/watch-parties.md). |

## Clients

- **Browser**. Open your server URL. The web player uses the formats your browser supports.
- **[Android](../user-guide/android.md)**. Choose a signed APK for the native video and game players, system media controls and offline files.
- **[Desktop](../user-guide/desktop.md)**. Get a Linux or Windows build and check its playback dependencies.
- **Apple platforms**. [iPhone, iPad, Mac and Apple TV builds](https://github.com/luebke-dev/streamarr/blob/main/apps/client/native/apple/README.md) are experimental and have different feature sets.

The guides use English button names. To change the language for your account, open **Settings → Languages**.
