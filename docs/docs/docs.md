---
description: Explore Streamarr’s media library, game streaming, watch parties and built-in downloaders. Find setup instructions for your server and clients.
---

# Welcome to Streamarr

**One self-hosted library for movies, TV series, music, games, books and audiobooks.**

## What is Streamarr?

Streamarr combines a media server, a music player, an EPUB reader, game streaming and library automation. Use one account to resume a series on another device, join a watch party or play a game from your GPU server.

## Explore the library

| Library | Features |
| --- | --- |
| [Movies](user-guide/movies.md) & [Shows](user-guide/shows.md) | TMDB/TVDB metadata, cast, trailers, localized translations |
| [Music](user-guide/music.md) | Artists, albums, songs; persistent player with queue, shuffle, lyrics, and song identification |
| [Games](user-guide/games.md) | IGDB metadata, Steam library import, playable in the browser via cloud streaming |
| [Books](user-guide/books.md) | OpenLibrary metadata and an in-app EPUB reader |
| [Audiobooks](user-guide/books.md#audiobooks) | Organize M4B titles and multi-file audiobooks in your Books library |
| Photos | Photo libraries share the same unified media model |

Explore people (actors, directors) across their filmography, and find everything with [search](user-guide/search.md) — typed autocomplete, saved filters, genre and platform browsing.

## Stream, cast, take it offline

- **Smart Play** — press play on something you don't have yet: it is searched on your indexers, downloaded, and streamed automatically
- **Real-time transcoding** — on-demand FFmpeg in disposable containers, delivered as HLS, with direct play when your device supports the codecs ([Streaming & Playback](user-guide/streaming.md))
- **Resume everywhere** — viewing history, continue watching, skip intro/outro markers, trickplay scrubbing
- **Audio & subtitles** — track selection, provider search, and per-user language preferences
- **Casting & offline** — Chromecast, AirPlay, and DLNA; remote-control your other signed-in devices; per-device offline downloads ([Devices, Casting & Offline](user-guide/devices.md))

!!! tip "Watch together"
    Start a [watch party](user-guide/watch-parties.md) and share the 6-digit code — play, pause, and seek stay in sync for everyone. Invite [friends](user-guide/friends.md) to your server first.

## Automate your library

Streamarr can replace your *arr stack. Configure your indexers and download clients once, then follow a series to have new episodes added to your library automatically.

- Newznab/Torznab [indexers](administration/indexers.md) with configurable quality and language scoring
- [Built-in downloaders](administration/downloaders.md#the-built-in-downloader-services) for Usenet, BitTorrent and Spotify
- Auto-download for monitored favorites, quality-upgrade scans, RSS sync, live download queue
- Rule-based [smart collections and poster overlays](administration/smart-collections.md), fed by Trakt, IMDb, Letterboxd, AniList, MyAnimeList, MDBList, and TMDB lists

## Multi-user by design

Local login and OIDC SSO, invite-based registration, groups with granular permissions, and parental controls. Optionally sell access with Stripe-backed [memberships and vouchers](administration/membership.md) — users manage their plan on the [membership page](user-guide/membership.md).

## Clients & languages

| Platform | Delivery |
|----------|----------|
| Web | Quasar SPA (Vue 3) |
| Desktop (Linux/macOS/Windows) | Tauri 2 |
| Android | Capacitor 7 |

The interface is fully available in **English** and **German**.

## Architecture

```mermaid
graph TB
    A[Web / Desktop / Android clients] --> B[Quasar Frontend]
    B --> C[FastAPI Backend]
    C --> D[(PostgreSQL)]
    C --> E[(Redis)]
    C --> G[(Elasticsearch)]
    C --> W[TaskIQ Workers]
    W --> H[Metadata providers<br/>TMDB · TVDB · IGDB · MusicBrainz · OpenLibrary · Spotify]
    C --> I[Newznab/Torznab indexers]
    C --> J[Downloader services<br/>usenet · torrent · spotify · SABnzbd · Deluge]
    C --> K[FFmpeg transcode containers<br/>Docker / Kubernetes Jobs]
    C --> L[Lightrays<br/>game streaming]
    A -.->|WebRTC| L
```

## Technology stack

| Component | Technology |
|-----------|------------|
| **Backend** | Python 3.13, FastAPI, SQLModel/SQLAlchemy async, TaskIQ, Alembic |
| **Frontend** | Vue 3, Quasar 2, Pinia, Video.js, epub.js |
| **Data** | PostgreSQL, Redis, Elasticsearch |
| **Transcoding** | jellyfin-ffmpeg in per-task containers (Intel QSV) |
| **Game streaming** | Lightrays — Rust, GStreamer, WebRTC |
| **Downloaders** | Rust — axum, librqbit, librespot, native NNTP |
| **Deployment** | Docker Compose, Helm/Kubernetes, Podman quadlets |

## Getting started

=== "As a user"

    1. Log in — or register with an invite link ([Account & Login](user-guide/account.md))
    2. Explore the [home page](user-guide/dashboard.md) and the libraries
    3. [Play media](user-guide/streaming.md), build [lists](user-guide/lists.md), mark [favorites](user-guide/favorites.md)
    4. Set up your [devices](user-guide/devices.md) for casting and offline, and start a [watch party](user-guide/watch-parties.md)

=== "As an administrator"

    1. [Install](getting-started/installation.md) Streamarr — Docker Compose, optional Linux installer, Helm, or Podman quadlets
    2. Follow the [quick start](getting-started/quick-start.md) through the setup wizard
    3. Create [libraries](administration/libraries.md) and configure [indexers](administration/indexers.md) and [download clients](administration/downloaders.md)
    4. Curate with [smart collections](administration/smart-collections.md), then set up [backups](administration/maintenance.md) and [monitoring](administration/monitoring.md)

## Next steps

- [Getting Started](getting-started/overview.md) — what you need and how the pieces fit
- [User Guide](user-guide/dashboard.md) — get to know the app
- [Administration](administration/overview.md) — configure the system
- [Deployment](deployment/overview.md) — Compose, Kubernetes, and quadlets in depth
- [Development](developer-guide/overview.md) — hack on Streamarr itself
