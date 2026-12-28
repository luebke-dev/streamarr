<p align="center">
  <img src="docs/docs/assets/logo.png" width="88" alt="Streamarr logo" />
</p>

<h1 align="center">Streamarr</h1>
<p align="center"><strong>One server. Endless entertainment.</strong></p>
<p align="center">
  <a href="https://github.com/luebke-dev/streamarr/releases"><img src="https://img.shields.io/github/v/release/luebke-dev/streamarr?include_prereleases&amp;sort=date&amp;color=1976d2&amp;label=&amp;logo=github&amp;logoColor=white" alt="Latest release including betas" /></a>
  <a href="https://github.com/luebke-dev/streamarr/actions/workflows/backend.yml?query=branch%3Amain"><img src="https://img.shields.io/github/actions/workflow/status/luebke-dev/streamarr/backend.yml?branch=main&amp;label=backend" alt="Backend CI" /></a>
  <a href="https://app.codecov.io/gh/luebke-dev/streamarr"><img src="https://img.shields.io/codecov/c/github/luebke-dev/streamarr/main?flag=backend&amp;label=backend%20coverage" alt="Backend test coverage" /></a>
  <a href="https://github.com/luebke-dev/streamarr/actions/workflows/frontend.yml?query=branch%3Amain"><img src="https://img.shields.io/github/actions/workflow/status/luebke-dev/streamarr/frontend.yml?branch=main&amp;label=frontend" alt="Frontend CI" /></a>
  <a href="https://github.com/luebke-dev/streamarr/actions/workflows/rust.yml?query=branch%3Amain"><img src="https://img.shields.io/github/actions/workflow/status/luebke-dev/streamarr/rust.yml?branch=main&amp;label=Rust" alt="Rust CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/luebke-dev/streamarr?color=1976d2" alt="MIT license" /></a>
  <a href="https://github.com/luebke-dev/streamarr"><img src="https://img.shields.io/github/stars/luebke-dev/streamarr?style=flat&amp;label=Stars&amp;color=1976d2" alt="GitHub stars" /></a>
</p>

<p align="center">
  <a href="https://streamarr.luebke.dev/getting-started/quick-start/"><img src="https://img.shields.io/badge/Quick_start-1976d2?logo=docker&amp;logoColor=white" alt="Quick start" /></a>
  <a href="https://streamarr.luebke.dev/apps/"><img src="https://img.shields.io/badge/Apps-1976d2" alt="Download apps" /></a>
  <a href="https://streamarr.luebke.dev/docs/"><img src="https://img.shields.io/badge/Docs-1976d2?logo=materialformkdocs&amp;logoColor=white" alt="Documentation" /></a>
  <a href="#screenshots"><img src="https://img.shields.io/badge/Screenshots-374151" alt="Screenshots" /></a>
  <a href="https://streamarr.luebke.dev/"><img src="https://img.shields.io/badge/Website-374151" alt="Streamarr website" /></a>
  <a href="https://github.com/luebke-dev/streamarr/issues"><img src="https://img.shields.io/badge/Issues-374151?logo=github&amp;logoColor=white" alt="Report an issue" /></a>
  <a href="https://discord.gg/q2fNSBRNFC"><img src="https://img.shields.io/badge/Discord-5865f2?logo=discord&amp;logoColor=white" alt="Join our Discord" /></a>
  <a href="https://github.com/sponsors/luebke-dev"><img src="https://img.shields.io/badge/Sponsor-bc246d?logo=githubsponsors&amp;logoColor=white" alt="Sponsor Streamarr" /></a>
</p>

Bring **movies, TV series, music, games, books and audiobooks** together on your own server. Play a game on your phone while a series runs in picture-in-picture. Queue an album while you browse, or open an EPUB right in your browser.

![Streamarr for Linux showing Resident Evil, games and episodes to resume, and recommended titles](docs/docs/assets/screenshots/desktop-home.jpg)

## Get started

See the [getting started guide](https://streamarr.luebke.dev/getting-started/overview/) to choose your hardware, install Streamarr and set up your first library.

## What's inside

- **One library.** Search across movies, TV series, music, games, books and audiobooks. Save favourites and build lists across libraries.
- **On-demand downloads.** With your own indexers and downloaders, Streamarr can fetch movies, TV episodes and music when you press Play. A fast connection lets you keep a smaller library on disk and save your favourites for the long term.
- **Media playback.** Play HDR video directly on compatible devices. When transcoding to H.264, Streamarr can tone-map HDR to SDR. Cast to another screen with Chromecast, AirPlay or DLNA.
- **Game streaming.** Stream games at up to **120 FPS** on supported hardware with Coordinator. Play with a controller, mouse and keyboard or touch controls.
- **[Shared installations](https://streamarr.luebke.dev/administration/shared-games/).** Install compatible PC games once. Players share the game files and keep their own saves and settings.
- **[Game releases](https://streamarr.luebke.dev/user-guide/games/#playing-a-game).** Search your indexers for PC and console game releases across supported platforms.
- **[Offline access](https://streamarr.luebke.dev/user-guide/devices/#offline-downloads).** With download permission, save movies, TV episodes, music and supported books on Android or desktop to watch, listen or read without a connection.
- **Android.** [Watch a series while you play](#playing-on-android) or save upcoming episodes automatically on unmetered Wi-Fi.
- **[Parties](https://streamarr.luebke.dev/user-guide/watch-parties/).** Watch in sync across devices, take turns controlling a single-player game or claim a free controller to join a multiplayer game.
- **[Couch Play](#couch-play).** Share one game with up to four controllers or run up to four independent game streams in split screen. Guests can [use a phone as a controller](#phone-controller) in a browser or the Android app.
- **Library automation.** Replace your *arr stack. Search indexers, follow new releases and manage Usenet and BitTorrent in one queue. The optional [YouTube downloader](https://streamarr.luebke.dev/administration/downloaders/#music-and-trailers-from-youtube) can fetch permitted music and trailers. Start watching while a download is in progress.
- **Access controls.** Set age limits, title restrictions, schedules and time budgets by library. Approve a single playback or give someone more time.
- **[Home Assistant](https://streamarr.luebke.dev/user-guide/home-assistant/).** [Install via HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=luebke-dev&repository=streamarr-home-assistant&category=integration) to browse your library and move playback between screens. Use the game sensor in automations, start a game on your PC or end a parked session.
- **[MCP access](https://streamarr.luebke.dev/administration/mcp/).** Let an assistant find titles, control your devices or start a game. Sign in through your browser or use a personal MCP key. Both start with catalog access. Grant game snapshots, controller input and keyboard or mouse control separately.

The interface is available in English and German. For a feature-by-feature tour, see the [documentation](https://streamarr.luebke.dev/docs/).

## Screenshots

### Movie details

![Interstellar with the Watch button and movie actions in one row and the cast beside the synopsis](docs/docs/assets/screenshots/movie.jpg)

### Video player

The timeline marks the intro in gold, the outro in purple and chapter breaks in white. Hover to preview a scene without interrupting playback.

[![Sintel playing in Streamarr with chapter ticks and both ends of the timeline highlighted](docs/docs/assets/screenshots/player.jpg)](https://streamarr.luebke.dev/#player)

<p align="center">
  <a href="docs/docs/assets/screenshots/player-intro.jpg"><img src="docs/docs/assets/screenshots/previews/player-intro-800.webp" width="49%" alt="Skip Intro and a scene preview above the timeline" /></a>
  <a href="docs/docs/assets/screenshots/player-outro.jpg"><img src="docs/docs/assets/screenshots/previews/player-outro-800.webp" width="49%" alt="Skip Credits during the purple outro segment" /></a>
</p>

*Sintel* © copyright Blender Foundation | [durian.blender.org](https://durian.blender.org/sharing/) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)

### Music

Start an album and keep browsing while it plays. Open the player to follow synchronized lyrics, change the queue or switch devices.

<p align="center">
  <a href="docs/docs/assets/screenshots/audio.jpg"><img src="docs/docs/assets/screenshots/previews/audio-800.webp" width="74%" alt="Enter the Wu-Tang (36 Chambers) with C.R.E.A.M. highlighted in the track list and playing in the mini player" /></a>
  <a href="docs/docs/assets/screenshots/music-player-mobile.jpg"><img src="docs/docs/assets/screenshots/previews/music-player-mobile-320.webp" width="23%" alt="C.R.E.A.M. by Wu-Tang Clan in the expanded phone player" /></a>
</p>

[Music library](https://streamarr.luebke.dev/#music) · [Full player](https://streamarr.luebke.dev/#music-player) · [Play queue](docs/docs/assets/screenshots/music-queue-mobile.jpg)

### Books and EPUB reader

Organize books into reading lists, open an EPUB from its cover and resume on another device.

<p align="center">
  <a href="docs/docs/assets/screenshots/books.jpg"><img src="docs/docs/assets/screenshots/previews/books-800.webp" width="49%" alt="Books library with two reading lists and fourteen covers" /></a>
  <a href="docs/docs/assets/screenshots/epub.jpg"><img src="docs/docs/assets/screenshots/previews/epub-800.webp" width="49%" alt="Alice’s Adventures in Wonderland open on two pages with an illustration of the White Rabbit" /></a>
</p>

### Games

Pick a title and press **Play** to stream it from your server. Coordinator runs native Linux games, Wine, RetroArch and standalone emulators. Choose which [platforms and stores](https://streamarr.luebke.dev/administration/game-streaming/#show-launchers-on-games) to offer. Players can [back up and restore supported game saves](https://streamarr.luebke.dev/user-guide/games/#back-up-and-restore-a-game) on Docker hosts.

Missing a game? Streamarr can search your [Newznab and Torznab indexers](https://streamarr.luebke.dev/administration/indexers/) for matching releases. Choose a version for your platform. PC games and some emulators need additional setup after download.

![Red Dead Redemption 2 above the Continue Playing row in the games library](docs/docs/assets/screenshots/games.jpg)

### Couch Play

Open **Parties → Couch Play** and choose two to four players.

- **Local multiplayer** runs one game with its own co-op or versus mode. Each player gets a controller.
- **Split screen** gives each player a separate stream of the same or a different game. On Linux with Wayland, the desktop app can also put [two players on each of two monitors](https://streamarr.luebke.dev/user-guide/watch-parties/#multiple-monitors-on-linux).

<p align="center">
  <a href="docs/docs/assets/screenshots/couch-local.jpg"><img src="docs/docs/assets/screenshots/previews/couch-local-800.webp" width="56%" alt="Couch Play with Local multiplayer selected for four players" /></a>
  <a href="docs/docs/assets/screenshots/couch-split.jpg"><img src="docs/docs/assets/screenshots/previews/couch-split-800.webp" width="28%" alt="Split screen in a four-player grid with player four choosing a different game" /></a>
</p>

### Phone controller

Short a controller? Open **Connect a phone** in the game toolbar. Everyone can scan the same QR code and open the [controller link](https://streamarr.luebke.dev/user-guide/watch-parties/#use-a-phone-as-a-controller) in a browser or the Streamarr Android app. Guests enter a name and tap **Join**. The host checks each code and assigns a player slot. No Streamarr account is required.

Your phone sends gamepad input only. Video and sound stay on the main screen. Use the touch controls or connect a USB or Bluetooth gamepad to your phone.

<p align="center">
  <a href="docs/docs/assets/screenshots/couch-phone.jpg"><img src="docs/docs/assets/screenshots/previews/couch-phone-800.webp" width="72%" alt="Player 2 using a phone as a controller with touch buttons and two sticks" /></a>
</p>

### Playing on Android

Customize your [touch controls](docs/docs/assets/screenshots/rdr-android-touch.jpg) or hide them when you use a gamepad. Watch a movie or episode in picture-in-picture while you play. The [desktop app shows both streams together](docs/docs/assets/screenshots/paired-session.jpg) so you can pick up the same session.

![A live game on a Google Pixel with the episode in the upper right and media controls below the game toolbar](docs/docs/assets/screenshots/rdr-android-pip.jpg)

### Compact layout

On smaller screens, the navigation moves to the bottom so you can switch between Home, Search and your libraries.

<p align="center">
  <img src="docs/docs/assets/screenshots/phone.jpg" width="31%" alt="Compact home screen with Spider-Man, unfinished titles and recommendations" />
  <img src="docs/docs/assets/screenshots/charge-detail.jpg" width="31%" alt="The Wild Robot with compact playback controls and the voice cast" />
  <img src="docs/docs/assets/screenshots/phone-games.jpg" width="31%" alt="Compact games library with recent games, new additions and platforms" />
</p>

Captured in the web app, the Linux desktop app and on a Google Pixel. [Screenshot credits](docs/docs/assets/screenshots/credits.md)

## Development

See the [developer guide](https://streamarr.luebke.dev/developer-guide/overview/) for local setup, tests and contribution guidelines.

## License

Streamarr is available under the [MIT license](LICENSE).
