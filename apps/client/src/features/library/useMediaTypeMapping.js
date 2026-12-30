import { getItemType, getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'

// Search results can also have an external ID without a local catalog entry.
export function localMediaGuid(item) {
  return item?.guid || (item?.in_library ? item.id : null)
}

/**
 * Maps a result.type (lowercased) to the upper-case media_type string expected
 * by the /api/search/get-or-import endpoint.
 */
const IMPORT_MEDIA_TYPE_MAP = {
  movies: 'MOVIES',
  shows: 'SHOWS',
  games: 'GAMES',
  books: 'BOOKS',
  music: 'MUSIC',
  artists: 'ARTISTS',
  albums: 'MUSIC',
  songs: 'SONGS',
}

/**
 * Composable bundling the small helper functions that translate a search
 * result object into different representations (media type, card type,
 * poster URL, stable key, subtitle).
 *
 * Stateless – safe to call from anywhere.
 */
export function useMediaTypeMapping() {
  function getMediaType(result) {
    return (result?.type || '').toLowerCase()
  }

  function getCardType(result) {
    return getItemType(result)
  }

  /**
   * Returns the upper-case media_type string used by the import endpoint.
   * Music providers share the artist, album and track result kinds.
   */
  function getImportMediaType(result) {
    if (result?.musicbrainz_id) {
      const musicType = result.music_type || 'album'
      if (musicType === 'artist') return 'ARTISTS'
      if (musicType === 'track') return 'SONGS'
      return 'MUSIC'
    }
    return IMPORT_MEDIA_TYPE_MAP[getMediaType(result)] || 'SHOWS'
  }

  function getPosterUrl(result) {
    return getMediaImageUrl(result, { preferBackdrop: false, width: 'w500', fallback: null })
  }

  function getResultKey(result) {
    if (result?.id) return result.id
    if (result?.musicbrainz_id)
      return ['mb', result.music_type || 'album', result.musicbrainz_id].join('-')
    if (result?.tmdb_id) return `tmdb-${result.type}-${result.tmdb_id}`
    return `${result?.type}-${result?.title}`
  }

  function getSubtitle(result) {
    const parts = []
    if (result?.music_type && result.description) parts.push(result.description)
    if (result?.release_date) parts.push(result.release_date.substring(0, 4))
    else if (result?.first_air_date) parts.push(result.first_air_date.substring(0, 4))
    if (result?.vote_average) parts.push(`${result.vote_average.toFixed(1)}`)
    return parts.join(' · ')
  }

  return {
    getMediaType,
    getCardType,
    getImportMediaType,
    getPosterUrl,
    getResultKey,
    getSubtitle,
  }
}
