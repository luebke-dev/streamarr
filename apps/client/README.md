# Streamarr clients

Web, desktop, Android and the experimental iOS client share the Vue 3 and Quasar interface in `src/`.

## What runs natively?

- **Android** builds the shared interface with Capacitor. The activity in
  `native/android/shell/MainActivity.java` hosts the WebView and dispatches input to the
  [Kotlin player plugin](native/android/README.md). The plugin in `native/android/streamarr-player`
  handles Media3 playback, game streaming, controllers and Android media controls.
  `Containerfile.android` builds both parts into the APK.
- **iPhone and iPad** use the same Quasar entry point. The iOS bridge under
  `native/apple` stores sessions in Keychain and configures the audio session.
  Playback currently uses WebKit. The Android plugin is platform-specific.
- **Linux and Windows** use the Tauri shell and native player in `src-tauri/`. See the [desktop guide](../../docs/docs/user-guide/desktop.md) for platform-specific dependencies.
- **Mac and Apple TV** share the initial SwiftUI library browser and AVPlayer.
  See [Apple build instructions and limitations](native/apple/README.md) for all three targets.

Keep shared screens and playback decisions in `src/`. Put OS-specific code in the
platform folders. Capacitor generates the Xcode and Gradle projects under
`src-capacitor/`, so make persistent changes in the source folders or build scripts.

## Stack

- **Vue 3** with Composition API (`<script setup>`)
- **Quasar 2** — UI framework (dark mode, Material Design Icons)
- **Vite** — build tooling
- **Pinia** — state management
- **Capacitor 7** — Android and iOS bridge
- **Video.js 8** — HLS playback with sprite thumbnails
- **vue-i18n** — English and German locales
- **Tauri 2** for Linux and Windows
- **SwiftUI and AVKit** — experimental Mac and Apple TV clients

## Features

- **Media browsing** — hero carousel, genre sections, trending lists, search
- **Playback** — HLS streaming with codec negotiation, quality selection, trickplay scrubbing
- **Music** — album and artist playback, a persistent mini player, lyrics, queues and playback handoff
- **Watch parties** — synchronized playback with WebSocket sync
- **Library management** — per-library settings, scoring config, naming rules
- **Admin panel** — indexers, downloaders, transcoding, users, groups, downloads, tasks
- **Games** with WebRTC, controller input, touch layouts and companion media
- **Books** with an EPUB reader and audiobooks
- **Release management** — search, score, download, blacklist, delete
- **Lists** — user lists, favorites, trending, likes, follows
- **Remote control** — control playback across devices
- **Responsive** — mobile, tablet, desktop layouts

## Quick start

From `apps/client` use Node 22 and Yarn Classic. Quasar listens on port 9000. It forwards API requests to port 8000 and the Coordinator WebSocket to port 8009. Start a [development backend](../../docs/docs/developer-guide/overview.md#running-the-full-stack) first.

```bash
yarn install --frozen-lockfile
yarn dev
```

For the desktop app use `yarn dev:tauri` in place of `yarn dev`.

## Commands

```bash
yarn dev            # development server with hot reload
yarn dev:tauri      # Tauri desktop development
yarn build          # production build
yarn build:tauri    # production desktop bundles
yarn build:ios      # prepare the iPhone and iPad Xcode project
yarn prepare:apple  # generate Mac and Apple TV targets with XcodeGen
yarn test:unit      # run tests (Vitest + happy-dom)
yarn test           # tests in watch mode
yarn lint           # ESLint
yarn format         # Prettier
```

## Project Structure

```
src/
  boot/           axios, websocket, remoteControl, i18n, desktop
  components/     reusable UI — HeroCarousel, MediaReleasesTable, ScoringConfigPanel, ...
  composables/    usePlay, useWebSocket, usePartyWebSocket, useMediaHelpers, ...
  i18n/           en-US, de-DE locale files
  layouts/        MainLayout, EmptyLayout, AdminLayout
  pages/          PlayPage, MediaDetailPage, SearchResultsPage, admin/*, ...
  stores/         auth, party, remoteControl, videoPlayer, audioPlayer (Pinia)
  utils/          shared helpers
src-capacitor/    bridge configuration, dependencies and generated mobile projects
native/
  android/        Kotlin player and input plugin
  apple/          iOS bridge, reusable Swift package, Mac and Apple TV app
src-tauri/
  capabilities/   Tauri window permissions
  src/            Rust desktop entrypoint
  tauri.conf.json desktop build and bundle config
```

## Key Patterns

- **Axios** auto-injects auth headers and refreshes tokens on 401 (`boot/axios.js`)
- **WebSocket** connection with automatic reconnect and channel subscriptions (`boot/websocket.js`)
- **Playback** detects client codecs, negotiates with backend, falls back to transcoding (`composables/usePlay.js`)
- **Real-time updates** — releases, downloads, files update via WebSocket events on MediaDetailPage
- **Scoring config** — admin sliders for resolution, source, codec, audio, language weights per library type

## License

[MIT](../../LICENSE).
