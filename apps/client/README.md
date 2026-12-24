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
- **Parties** synchronize video playback and shared game sessions
- **Library management** — per-library settings, scoring config, naming rules
- **Admin panel** — indexers, downloaders, transcoding, users, groups, downloads, tasks
- **Games** with WebRTC, physical controllers, touch layouts and Couch Play guest controls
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
yarn build:android  # prepare the Android Gradle project
yarn build:ios      # prepare the iPhone and iPad Xcode project
yarn prepare:apple  # generate Mac and Apple TV targets with XcodeGen
yarn test:unit      # run tests (Vitest + happy-dom)
yarn test           # tests in watch mode
yarn lint           # ESLint
yarn check:architecture  # module boundaries, cycles, dead modules and duplicate functions
yarn format         # Prettier
```

## Project structure

Start in `src/features/<area>/` for a screen or flow. The [developer guide](../../docs/docs/developer-guide/overview.md#client-modules) describes the dependency rules.

```
src/
  features/       pages, components, stores, services and tests by feature
  shared/         API transport, session, devices, navigation and reusable UI
  platform/       browser, Android and desktop adapters
  boot/           Quasar startup and event wiring
  layouts/        MainLayout, EmptyLayout and AdminLayout
  router/         route definitions and guards
  stores/         Pinia initialization
  i18n/           parallel en-US and de-DE message modules
  css/            theme and global styles
test/vitest/      shared Vitest setup and cross-feature checks
src-capacitor/    bridge configuration, dependencies and generated mobile projects
native/
  android/        shell, Kotlin player and controller plugin
  apple/          iOS bridge, reusable Swift package, Mac and Apple TV app
src-tauri/
  capabilities/   Tauri window permissions
  player/         Rust media and game player
  src/            Rust desktop entrypoint and native commands
  tauri.conf.json desktop build and bundle config
```

## Where to start

- HTTP requests use `src/shared/api/client.js`. The [Axios boot module](src/boot/axios.js) attaches credentials and handles token refresh.
- [Playback](src/features/playback/usePlay.js) negotiates the stream using [device capabilities](src/platform/capabilities.js).
- [Couch Play](src/features/gaming/couch-play/) manages local seats. The [controller modules](src/features/gaming/controllers/) read input and forward it to the assigned player. [Parties](src/features/parties/) manage membership and shared playback.
- Add a feature test under its own `tests/` directory. Run a focused set with `yarn test:unit couch-play`.

## License

[MIT](../../LICENSE).
