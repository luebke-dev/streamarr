---
description: Choose metadata providers for artwork, cast, credits, music and books. Test provider access and troubleshoot missing Streamarr details.
---

# Metadata providers

Open **Administration → Metadata** or use **Metadata** during setup. These services supply information about your media. File searches and transfers use [indexers](indexers.md) and [downloaders](downloaders.md).

## Choose a source

| Provider | What it supplies | What to enter |
| --- | --- | --- |
| Local NFO / Artwork | Information and artwork alongside existing files | No provider account |
| TMDB | Movie and TV details, artwork, translations and cast | API read access token in the API key field |
| TheTVDB | Series information | API key and a subscriber PIN if applicable |
| IGDB | Games, platforms and artwork | Twitch developer client ID and secret |
| MusicBrainz | Artists, albums, recordings and release tracklists | No credentials |
| Spotify | Optional artist, album and track metadata | Client ID and secret |
| Shazam | Music identification from video audio | No credentials |

[Books](../user-guide/books.md) also use Open Library and local book metadata. Open Library is integrated into the book search flow. Spotify does not supply audio files for the music player. For local albums, start with [file organization](../user-guide/music.md#organize-files).

## Configure and test

1. Expand the provider. Check whether it needs credentials.
2. Enter credentials for the correct application. For example, an IGDB developer client secret and a Twitch broadcast key serve different purposes.
3. Use **Test Connection** when available, then **Save**.
4. Open a known title and use **Refresh Metadata** where available. Check the title, year, artwork and cast before refreshing the rest of the library.

## Missing or incorrect information

- Check local sidecars, filenames and the media type. A movie and a show may share the same numeric provider ID.
- For a season, check the parent show and the selected season number. For a song, verify artist, album, disc and track tags.
- Review [Tasks and Logs](monitoring.md) for recent errors, especially authentication failures or rate limits. A successful provider test does not guarantee artwork or cast for every title.
- If the title has metadata but no playable source, follow [the acquisition flow](acquisition.md).

## Plugin package registry

When subscriptions are enabled, **Subscription Packages → Plugin Runtime Metadata** displays registry information. The server also keeps repository and package metadata under `/api/plugins`. Its registry records versions, capabilities and lifecycle state. It does not execute downloaded plugin code. The built-in library types are managed under [Libraries](libraries.md).
