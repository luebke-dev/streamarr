---
title: Acknowledgements
description: Meet the people and projects behind Streamarr’s library, players, game streaming and metadata.
---

# Thank you

To everyone who shared code, documented a protocol, maintained an emulator core or corrected a track listing, thank you. We couldn’t have built Streamarr without you.

## Code we learned from

We used these projects’ source code as a reference for Streamarr’s architecture and implementation.

- **Split screen.** [CouchPlay by hikaps](https://github.com/hikaps/couchplay) was the basis for [Streamarr’s Couch Play](user-guide/watch-parties.md#couch-play-on-one-device). Each player can run a separate copy of a game on the same screen with their own controller, even when the game has no local multiplayer mode.
- **Library scans.** [Jellyfin](https://jellyfin.org/) guided how we match files on disk to existing catalog entries.
- **Desktop playback.** [Moonlight Qt](https://github.com/moonlight-stream/moonlight-qt) showed us how to decode game streams in a native client. [Jellyfin Desktop](https://github.com/jellyfin/jellyfin-desktop) guided our integration of mpv.
- **Release matching.** [Sonarr](https://sonarr.tv/) and [Radarr](https://radarr.video/) helped us match releases to episodes and movies, rank quality and decide when to upgrade a file.
- **Usenet.** We learned from [SABnzbd](https://sabnzbd.org/), especially its [article cache](https://github.com/sabnzbd/sabnzbd/blob/develop/sabnzbd/articlecache.py) and how it retries missing articles on backup servers.

For Steam and GE-Proton, we adapted [Moby’s default seccomp profile](https://github.com/moby/moby/blob/v26.1.5/profiles/seccomp/default.json). Our [profile and its license](https://github.com/luebke-dev/streamarr/tree/main/services/coordinator/src/runtime/steam) live together in the Coordinator source.

## Ideas we borrowed

- **Browsing and listening.** [Jellyfin Vue](https://github.com/jellyfin/jellyfin-vue) influenced how we explore a cast and resume a show. [Jellyamp](https://github.com/jellyfin-archive/jellyamp) and [Plexamp](https://www.plex.tv/plexamp/) shaped our music player.
- **Game streaming.** [Moonlight](https://moonlight-stream.org/) and [Sunshine](https://github.com/SunshineStream/Sunshine) set our expectations for responsive controls. [Wolf](https://github.com/games-on-whales/wolf) from [Games on Whales](https://github.com/games-on-whales) showed us how several people could share one gaming host. [Lutris](https://lutris.net/) inspired our per-game settings.
- **Automation.** Jellyseerr, now part of [Seerr](https://github.com/seerr-team/seerr), inspired media requests. We drew on [Lidarr](https://lidarr.audio/) for album matching, [Deluge](https://deluge-torrent.org/) for the download queue and [TRaSH Guides](https://trash-guides.info/) for file naming.
- **Library management.** [Kometa](https://github.com/Kometa-Team/Kometa), formerly Plex Meta Manager, inspired smart collections and poster overlays. We looked to [Tautulli](https://tautulli.com/) for playback statistics and to [Tdarr](https://tdarr.io/) and [Unmanic](https://docs.unmanic.app/) for ways to save disk space.
- **Self-hosting.** [Home Assistant](https://www.home-assistant.io/) helped shape our approach to remote access and mobile notifications. [HACS](https://hacs.xyz/) makes our [Home Assistant integration](user-guide/home-assistant.md) easy to install.

## Open metadata and community projects

Thank you to the people who enter track listings, match cover art to releases and keep these databases open.

- **Music.** [MusicBrainz](https://musicbrainz.org/) editors connect artists, recordings and releases, making [Release Radar](user-guide/music.md#release-radar) possible. Listeners who share their plays with [ListenBrainz](https://listenbrainz.org/) help us highlight popular tracks and find related artists. The [MetaBrainz Foundation](https://metabrainz.org/projects) supports both projects.
- **Artist biographies.** [Wikidata](https://www.wikidata.org/) contributors connect MusicBrainz artists to articles by [Wikipedia](https://www.wikipedia.org/) volunteers. These links help us show the right biography when two bands share a name.
- **Album covers.** Contributors to the [Cover Art Archive](https://coverartarchive.org/), a joint project of MusicBrainz and the [Internet Archive](https://archive.org/), match artwork to individual releases.
- **Lyrics.** Servers can search [LRCLIB](https://lrclib.net/) for lyrics that contributors have synchronized with individual recordings.
- **Books.** Volunteers at [Open Library](https://openlibrary.org/), an Internet Archive project, catalog works and editions so we can match a book to its cover.

## More catalogs, lists and artwork

We also thank [TMDB](https://www.themoviedb.org/) and [TheTVDB](https://thetvdb.com/) contributors for movie and TV information and [IGDB](https://api-docs.igdb.com/) contributors for game details, artwork and platform data. [ShazamIO](https://github.com/shazamio/ShazamIO) connects us to [Shazam](https://www.shazam.com/) to identify music playing in a scene.

Thanks to the people who curate lists on Trakt, MDBList, IMDb, Letterboxd, AniList and MyAnimeList. Our [smart collections](administration/smart-collections.md#builders) can use these lists and charts, including MyAnimeList data through [Jikan](https://jikan.moe/).

See the [launcher icon credits](administration/game-streaming.md#how-detection-works) and [screenshot credits](assets/screenshots/credits.md) for the artwork and media shown in Streamarr and this guide.

## Libretro, RetroArch and emulator cores

[Libretro](https://www.libretro.com/) defines the interface between [RetroArch](https://www.retroarch.com/) and its emulator cores. Thank you to the teams behind [mGBA](https://mgba.io/), [Mupen64Plus-Next](https://github.com/libretro/mupen64plus-libretro-nx), [Snes9x](https://www.snes9x.com/) and all the other [cores](administration/game-streaming.md#supported-systems) and [standalone emulators](administration/game-streaming.md#standalone-emulators) we support.

## Tools we use

### PC games and streaming

[Gamescope](https://github.com/ValveSoftware/gamescope) gives games a display inside the runner. Coordinator captures and streams games with [gst-wayland-display](https://github.com/games-on-whales/gst-wayland-display), [GStreamer](https://gstreamer.freedesktop.org/) and [WebRTC](https://webrtc.org/).

[Wine](https://gitlab.winehq.org/wine/wine), [Proton](https://github.com/ValveSoftware/Proton), [GE-Proton](https://github.com/GloriousEggroll/proton-ge-custom), [umu](https://github.com/Open-Wine-Components/umu-launcher), [DXVK](https://github.com/doitsujin/dxvk) and [vkd3d-proton](https://github.com/HansKristian-Work/vkd3d-proton) help run Windows games on Linux. We also thank [Kron4ek](https://github.com/Kron4ek/Wine-Builds) for maintaining Wine builds.

[Legendary](https://github.com/legendary-gl/legendary), [Heroic’s GOGDL](https://github.com/Heroic-Games-Launcher/heroic-gogdl) and [Nile](https://github.com/imLinguin/nile) connect players to Epic, GOG and Amazon Games. [Ludusavi](https://github.com/mtkennerly/ludusavi) helps us find and back up PC game saves.

### Watching, listening and reading

[FFmpeg](https://ffmpeg.org/) converts video. [Chromaprint](https://github.com/acoustid/chromaprint) helps us spot recurring intros by comparing audio across episodes. [Video.js](https://videojs.org/), [mpv](https://mpv.io/) and [Media3 ExoPlayer](https://developer.android.com/media/media3/exoplayer) power playback on the web, desktop and Android. Our readers use [EPUB.js](https://github.com/futurepress/epub.js) and [PDF.js](https://mozilla.github.io/pdf.js/).

### Downloads and networking

Our downloaders use [librqbit](https://github.com/ikatson/rqbit) for BitTorrent and [yt-dlp](https://github.com/yt-dlp/yt-dlp) for trailers and permitted music downloads. [BoringTun](https://github.com/cloudflare/boringtun) and [smoltcp](https://github.com/smoltcp-rs/smoltcp) let us run [WireGuard](https://www.wireguard.com/) inside the Usenet and torrent downloaders.

### Apps and server

We build our interface with [Vue](https://vuejs.org/) and [Quasar](https://quasar.dev/). [Tauri](https://tauri.app/) and [Capacitor](https://capacitorjs.com/) connect it to the desktop and Android. [FastAPI](https://fastapi.tiangolo.com/), [PostgreSQL](https://www.postgresql.org/), [Redis](https://redis.io/) and [Taskiq](https://github.com/taskiq-python/taskiq) help our server manage the library and background jobs.
