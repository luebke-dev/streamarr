<p align="center">
  <img src="docs/docs/assets/logo.png" width="88" alt="Streamarr logo" />
</p>

<h1 align="center">Streamarr</h1>
<p align="center"><strong>One server. Endless entertainment.</strong></p>
<p align="center">
  <a href="https://github.com/luebke-dev/streamarr/releases"><img src="https://img.shields.io/github/v/release/luebke-dev/streamarr?include_prereleases&amp;sort=date&amp;color=1976d2&amp;label=&amp;logo=github&amp;logoColor=white" alt="Latest release including betas" /></a>
  <a href="https://github.com/luebke-dev/streamarr/actions/workflows/backend.yml?query=branch%3Amain"><img src="https://img.shields.io/github/actions/workflow/status/luebke-dev/streamarr/backend.yml?branch=main&amp;label=backend" alt="Backend CI" /></a>
  <a href="https://github.com/luebke-dev/streamarr/actions/workflows/backend.yml?query=branch%3Amain"><img src="https://raw.githubusercontent.com/luebke-dev/streamarr/badges/backend-coverage.svg" alt="Backend test coverage" /></a>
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

The preview Compose file pins a tested build by image digest. See [updates and recovery](https://streamarr.luebke.dev/administration/updates/) before upgrading. For a fresh install on Linux with Docker Compose 2.24 or newer, run

```bash
mkdir streamarr && cd streamarr
curl -fsSLo compose.yaml https://raw.githubusercontent.com/luebke-dev/streamarr/main/deployment/docker/docker-compose.yml
docker compose up -d --wait --wait-timeout 300
docker compose run --rm --no-deps backend python -m streamarr.runtime.setup_key
```

Paste the setup key from the last command into the wizard. It expires after 30 minutes and stops working when the first account is created. Run the command again to replace an expired key. Keep it private.

Open [Streamarr](http://localhost:3000/install) on the host to create your admin account and scan your first library. Streamarr generates its keys on first start and listens on localhost by default.

Compose starts one [Lightrays host](https://streamarr.luebke.dev/administration/lightrays/) for playback, media analysis and transcoding, plus the Link gateway and both built-in downloaders. Only the trusted Lightrays service receives the Docker socket. This grants control of the host and lets it launch a private container for each FFmpeg task. CPU playback works out of the box. Give Lightrays access to GPUs in Docker and assign them to tasks in Streamarr. Running game containers requires [host permission](https://streamarr.luebke.dev/getting-started/installation/#game-containers). Remote access and downloads stay under your control.

[Remote setup, gaming and transcoding](https://streamarr.luebke.dev/getting-started/installation/) · [Compose file](deployment/docker/docker-compose.yml)

### Android and desktop

[Download clients for Android, Linux and Windows](https://github.com/luebke-dev/streamarr/releases) · [Android guide](https://streamarr.luebke.dev/user-guide/android/) · [Desktop guide](https://streamarr.luebke.dev/user-guide/desktop/)

The native apps support media playback and native game streaming. On Windows, install GStreamer and mpv first. CalVer betas include signed Android APKs, desktop installers with Sigstore bundles and SHA-256 checksums.

## What's inside

- **One library.** Search across movies, TV series, music, games, books and audiobooks. Save favourites and build lists across libraries.
- **Media playback.** Play HDR video directly on compatible devices. When transcoding to H.264, Streamarr can tone-map HDR to SDR. Cast to another screen with Chromecast, AirPlay or DLNA.
- **Game streaming.** Stream games at up to **120 FPS** on supported hardware with Lightrays. Play with a controller, mouse and keyboard or touch controls.
- **Android.** [Watch a series while you play](#playing-on-android). Users with download permission can also save movies and episodes on their device for offline playback.
- **Watch together.** Share a six-digit code to start a synchronised watch party or control playback on another screen in your home.
- **Library automation.** Replace your *arr stack. Search indexers, follow new releases and manage built-in Usenet and BitTorrent downloaders in one queue. Start watching while a download is in progress.
- **Access controls.** Invite users, set group permissions and manage parental controls from the admin interface.
- **[MCP access](https://streamarr.luebke.dev/administration/mcp/).** Connect assistants over HTTPS. Each key starts with catalog access. Choose whether it can also control your players, join groups or manage personal media.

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

Pick a title and press **Play** to stream it from your server. Streamarr uses Lightrays for game streaming and supports Steam, Wine and RetroArch.

![Red Dead Redemption 2 above the Continue Playing row in the games library](docs/docs/assets/screenshots/games.jpg)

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

The root `compose.yaml` uses published images. For local builds, prepare a separate checkout with the [development configuration](docs/docs/developer-guide/overview.md#running-the-full-stack). Run these commands there after creating the development `.env`.

```bash
docker compose -f compose.dev.yaml config -q
docker compose -f compose.dev.yaml up -d --build
```

The [repository layout](docs/docs/developer-guide/overview.md#monorepo-layout) separates the [server](apps/server/), [client](apps/client/), [Rust services](services/) and [deployment files](deployment/). The [project website](https://github.com/luebke-dev/streamarr-website) has its own repository.

Backend is Python (FastAPI) with background workers, frontend is Vue/Quasar, and the downloader and game-streaming services are Rust. The [developer guide](https://streamarr.luebke.dev/developer-guide/overview/) covers running the parts individually, the monorepo layout, tests, and linting.

Follow the [development setup](docs/docs/developer-guide/overview.md#git-hooks) and run `prek install` once per clone. Use [Conventional Commits](https://www.conventionalcommits.org/), for example `fix(setup): keep library edits in the wizard`.

Keep local configuration and secrets out of Git. The [example environment file](deployment/docker/.env.example) lists the four common deployment settings.

## License

Streamarr is available under the [MIT license](LICENSE).
