<p align="center">
  <img src="docs/docs/assets/logo.png" width="88" alt="Streamarr logo" />
</p>

<h1 align="center">Streamarr</h1>
<p align="center"><strong>Self-hosted media and game streaming in one library.</strong></p>
<p align="center">
  <a href="https://streamarr.luebke.dev/getting-started/quick-start/">Quick start</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#playing-on-android">Android gameplay</a> ·
  <a href="https://streamarr.luebke.dev/">Website</a> ·
  <a href="https://streamarr.luebke.dev/demo/">Live demo</a> ·
  <a href="https://streamarr.luebke.dev/docs/">Documentation</a> ·
  <a href="https://github.com/luebke-dev/streamarr/issues">Report an issue</a> ·
  <a href="LICENSE">MIT license</a>
</p>

Watch a film, pick up a series or launch a game from the same home server. Streamarr brings movies, shows, music, games, books and photos together with shared search, accounts and lists. It runs on your hardware without subscriptions, license tiers or telemetry.

![Streamarr home screen featuring Sintel and a row of Blender Open Movies](docs/docs/assets/screenshots/home.jpg)

[Try the demo](https://streamarr.luebke.dev/demo/) to search and play [open films](https://streamarr.luebke.dev/assets/screenshots/credits/#demo) in the web client. Your guest session resets on reload or after 30 minutes of inactivity. Game streaming needs your own GPU host.

## Get started

On a fresh Linux machine, clone the repository and run the installer.

```bash
git clone https://github.com/luebke-dev/streamarr.git
sudo bash streamarr/deployment/install.sh
```

It installs Docker, generates the secrets, and starts the stack. Setting things up by hand is just as supported — Docker Compose, Kubernetes (Helm), and Podman quadlets all live in [`deployment/`](deployment/). The [quick start](https://streamarr.luebke.dev/getting-started/quick-start/) then walks you through the setup wizard, your first library, and indexers.

### Desktop preview

[Download Preview 4 for Linux and Windows](https://github.com/luebke-dev/streamarr/releases/tag/desktop-preview-2026.2.1-4) · [Setup guide](https://streamarr.luebke.dev/user-guide/desktop/)

Both clients support media playback and native game streaming. On Windows, install GStreamer and mpv first. The release includes SHA-256 checksums for the unsigned installers.

## What's inside

- **One library.** Search across movies, shows, music, games, books and photos. Save favourites and build lists across libraries.
- **Media playback.** Play files directly on compatible devices or let the server transcode them. Cast to another screen with Chromecast, AirPlay or DLNA.
- **Game streaming.** Pick a game from your library and play over Lightrays with a controller, mouse and keyboard or touch controls.
- **Android.** [Watch a series while you play](#playing-on-android). Users with download permission can also save movies and episodes on their device for offline playback.
- **Watch together.** Share a six-digit code to start a synchronised watch party or control playback on another screen in your home.
- **Automated downloads.** Search configured indexers, follow new releases and choose quality and language preferences. Start watching while a download is in progress.
- **Access controls.** Invite users, set group permissions and manage parental controls from the admin interface.

The interface is available in English and German. For a feature-by-feature tour, see the [documentation](https://streamarr.luebke.dev/docs/).

## Screenshots

### Movie details

![Charge with its synopsis, Watch button and a row of similar films](docs/docs/assets/screenshots/movie.jpg)

### Games

Pick a title and press **Play** to stream it from your server. Streamarr uses Lightrays for game streaming and supports Steam, Wine and RetroArch.

![Games library featuring The Battle for Wesnoth above the Ready to play row](docs/docs/assets/screenshots/games.jpg)

### Playing on Android

Play **Red Dead Redemption** and watch **11.22.63** on the same screen. These captures come from a Google Pixel connected to a live Lightrays session. The native Android game client is experimental.

![Red Dead Redemption on a Pixel with touch controls, live stream statistics and the playback bar for 11.22.63 above the video](docs/docs/assets/screenshots/rdr-android-pip.jpg)

- **Pick something to watch or listen to.** Tap an empty area of the game to reveal the toolbar. In trackpad mode, tap the top edge. Open **Media** to resume a series, choose a movie or play music.
- **Control playback.** Use the row below the toolbar to seek or change episodes. Double-tap the video to pause or resume. Skip buttons appear when an episode has matching markers.
- **Position the video.** Drag from the middle of the video. It moves out of the way when the toolbar opens and returns when it closes. Tap the lock to keep the video in place and prevent stray taps from opening the toolbar.

<details>
<summary>Locked screen and separate audio controls</summary>

Tap the padlock at the top to unlock the toolbar. You can still double-tap the video or swipe up and down along its right edge to change the video volume.

![Locked gameplay with the toolbar hidden, a padlock at the top and the episode in the upper right](docs/docs/assets/screenshots/rdr-android-locked.jpg)

Tap the speaker in the toolbar to open **Volume**. The first slider adjusts Android media volume. The other two let you turn down the game while keeping the dialogue audible.

![Android volume mixer with separate sliders for system media, game sound and video sound during Red Dead Redemption](docs/docs/assets/screenshots/rdr-android-mixer.jpg)

</details>

<details>
<summary>Touch layouts and gameplay with the controller hidden</summary>

Open **Customize touch controls** → **This game** to start with a copy of your default layout. Choose **Edit layout** to move or resize the video and controls. The D-pad and ABXY buttons each move as a group. Switching back to **Default** keeps your custom layout for later.

For long stretches of movement, enable **Stick lock** for either stick. Drag to the outer ring until the lock appears, then lift your thumb. Tap the stick to release it.

![Red Dead Redemption streamed to a Pixel with Streamarr’s virtual sticks, triggers and buttons visible](docs/docs/assets/screenshots/rdr-android-touch.jpg)

![The Android session at the ranch with the virtual controller hidden](docs/docs/assets/screenshots/rdr-android.jpg)

</details>

### Mobile web

Browse your library, check a movie’s details or start a game from a phone browser.

<p align="center">
  <img src="docs/docs/assets/screenshots/phone.jpg" width="31%" alt="Mobile home screen featuring Spring and the Home, Search and Library tabs" />
  <img src="docs/docs/assets/screenshots/charge-detail.jpg" width="31%" alt="Charge movie details with playback controls and similar films" />
  <img src="docs/docs/assets/screenshots/phone-games.jpg" width="31%" alt="Mobile games library with a featured game and a row of posters" />
</p>

The web screenshots use a sample library. The Android screenshots show live gameplay. [Artwork credits](docs/docs/assets/screenshots/credits.md)

## Development

The whole stack builds from the repository root — after a `.env` with at least `SECRET_KEY`, `DATABASE_URL` and `REDIS_URL`:

```bash
docker compose up -d --build
```

Backend is Python (FastAPI) with background workers, frontend is Vue/Quasar, and the downloader and game-streaming services are Rust. The [developer guide](https://streamarr.luebke.dev/developer-guide/overview/) covers running the parts individually, the monorepo layout, tests, and linting.

Secrets are never committed; each subproject ships its own `.env.example` template.

## License

MIT — see [LICENSE](LICENSE). Use it, fork it, ship it; the only thing asked in
return is that the copyright notice travels along.
