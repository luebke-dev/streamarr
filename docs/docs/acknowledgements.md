---
title: Acknowledgements
description: Meet the people and projects behind the ideas, players and streaming tools that made Streamarr possible.
---

# Thank you

When one person streams a game and another watches a film from the same server, they're relying on years of work by many different communities.

To everyone who wrote code, documented a protocol, reported a bug or shared a fix in the projects below, thank you. We couldn't have built Streamarr without your work.

## Ideas we borrowed

- **Media libraries.** [Jellyfin](https://jellyfin.org/) and [Jellyfin Vue](https://github.com/jellyfin/jellyfin-vue) shaped how we browse a collection, explore a cast and pick up a show on another device. [Jellyamp](https://github.com/jellyfin-archive/jellyamp) and [Plexamp](https://www.plex.tv/plexamp/) made us think about what a dedicated music player should feel like.
- **Game streaming.** [Moonlight](https://moonlight-stream.org/) and [Sunshine](https://github.com/SunshineStream/Sunshine) set our expectations for responsive controls. [Wolf](https://github.com/games-on-whales/wolf) from [Games on Whales](https://github.com/games-on-whales) showed us how several people could play different games on one host.
- **Finding media.** [Radarr](https://radarr.video/), [Sonarr](https://sonarr.tv/) and [Lidarr](https://lidarr.audio/) gave us a starting point for matching releases to movies, episodes and albums. [Jellyseerr](https://github.com/seerr-team/seerr), now part of Seerr, inspired the way viewers can request a missing title.
- **Collections and downloads.** [Kometa](https://github.com/Kometa-Team/Kometa), formerly Plex Meta Manager, inspired smart collections and poster overlays. [Deluge](https://deluge-torrent.org/) and [SABnzbd](https://sabnzbd.org/) informed how we show queue progress and handle transfers.
- **Self-hosting.** [Home Assistant](https://www.home-assistant.io/) helped us design optional remote access and mobile notifications for people who run their own server.

## Tools we use

When you start a game, Coordinator uses [GStreamer](https://gstreamer.freedesktop.org/) and the Games on Whales [gst-wayland-display](https://github.com/games-on-whales/gst-wayland-display) compositor to capture the game. [FFmpeg](https://ffmpeg.org/) handles video conversion. [mpv](https://mpv.io/) powers desktop video playback and [Media3 ExoPlayer](https://developer.android.com/media/media3/exoplayer) powers playback on Android.

The built-in torrent downloader uses [librqbit](https://github.com/ikatson/rqbit). The [MusicBrainz](https://musicbrainz.org/) community helps us connect artists, albums and recordings.

For the films, music, books and artwork shown in our documentation, see the [screenshot credits](assets/screenshots/credits.md).
