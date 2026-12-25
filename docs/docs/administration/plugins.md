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
| ListenBrainz | Optional popularity rankings and related artists for radio | User token |
| Shazam | Music identification from video audio | No credentials |

[Books](../user-guide/books.md) also use Open Library and local book metadata. Open Library is integrated into the book search flow. For local albums, start with [file organization](../user-guide/music.md#organize-files).

## Music

MusicBrainz works without an account. By default, Streamarr sends music-specific searches to MusicBrainz. Enable **Also send general searches to MusicBrainz** to include the catalog in unfiltered searches. Enable **Load artist biographies from linked Wikipedia articles** to look up linked articles through Wikidata. Refresh an artist to apply this to an existing profile.

To enable **Popular tracks**, copy your user token from [ListenBrainz settings](https://listenbrainz.org/settings/) into the ListenBrainz provider, save it and select **Test Connection**. Streamarr sends the artist's MusicBrainz ID for popularity rankings and related artists in [artist radio](../user-guide/music.md#mixes-and-artist-radio). Listening history stays on your server. Clear the token and save to use personal play counts and local artist and genre matches only.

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
