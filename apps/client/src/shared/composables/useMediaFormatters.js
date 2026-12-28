/**
 * Unified formatting and image URL utilities for media items.
 *
 * This is the SINGLE SOURCE OF TRUTH for:
 * - Duration/time formatting
 * - Date formatting
 * - File size formatting
 * - Artwork image URL building
 * - Media item type detection and property access
 *
 * Do NOT duplicate these functions elsewhere.
 */

import { getServerUrl } from 'src/platform/authStorage'
import { overlayServeUrl } from 'src/shared/utils/posterUrls'

// ─────────────────────────────────────────────────────────────────────────────
// Artwork Image URLs
// ─────────────────────────────────────────────────────────────────────────────

const TMDB_IMAGE_BASE = 'https://image.tmdb.org/t/p'
const ARTWORK_PROXY_HOSTS = new Set([
  'coverartarchive.org',
  'image.tmdb.org',
  'images.igdb.com',
  'shared.fastly.steamstatic.com',
  'blz-contentstack-images.akamaized.net',
  'covers.openlibrary.org',
  'i.scdn.co',
])

function artworkCacheEnabled() {
  const override =
    typeof localStorage !== 'undefined'
      ? localStorage.getItem('streamarr_artwork_cache_enabled')
      : null
  if (override != null) return ['1', 'true', 'yes', 'on'].includes(override.toLowerCase())
  return ['1', 'true', 'yes', 'on'].includes(
    String(import.meta.env.VITE_ARTWORK_CACHE_ENABLED ?? 'true').toLowerCase(),
  )
}

function canProxyArtwork(url) {
  try {
    const parsed = new URL(url)
    return ARTWORK_PROXY_HOSTS.has(parsed.hostname.toLowerCase())
  } catch {
    return false
  }
}

function getArtworkProxyUrl(url) {
  if (!artworkCacheEnabled() || !canProxyArtwork(url)) return url
  const baseUrl = getServerUrl().replace(/\/$/, '')
  return `${baseUrl}/api/media/images/proxy?url=${encodeURIComponent(url)}`
}

/**
 * Build a display URL for artwork from local paths, remote URLs or provider paths.
 * Remote provider URLs are routed through the optional streamarr artwork cache when enabled.
 *
 * @param {string} source - Local URL, remote URL, or provider image path.
 * @param {Object} options
 * @param {string} options.provider - Provider path namespace. Currently "tmdb" for relative paths.
 * @param {string} options.size - Provider size key (e.g. w300, w500, w1280, original).
 * @returns {string|null} Full URL or null if no path
 */
export function getArtworkImageUrl(source, { provider = 'tmdb', size = 'w500' } = {}) {
  if (!source) return null
  if (source.startsWith('//')) source = 'https:' + source
  if (source.startsWith('/api/media/images/proxy?'))
    return getServerUrl().replace(/\/$/, '') + source
  if (
    source.startsWith('/api/') ||
    source.startsWith('/icons/') ||
    source.startsWith('blob:') ||
    source.startsWith('data:')
  ) {
    return source
  }
  if (source.startsWith('http')) return getArtworkProxyUrl(source)
  if (provider === 'tmdb') return getArtworkProxyUrl(`${TMDB_IMAGE_BASE}/${size}${source}`)
  return source
}

/**
 * TMDB compatibility helper for existing call sites.
 * Prefer getArtworkImageUrl() for new code.
 */
export function getTmdbImageUrl(path, size = 'w500') {
  return getArtworkImageUrl(path, { provider: 'tmdb', size })
}

/** Poster URL (default w500) */
export function getTmdbPosterUrl(posterPath, size = 'w500') {
  return getArtworkImageUrl(posterPath, { provider: 'tmdb', size })
}

/** Backdrop URL (default w1280) */
export function getTmdbBackdropUrl(backdropPath, size = 'w1280') {
  return getArtworkImageUrl(backdropPath, { provider: 'tmdb', size })
}

/** Still image URL for episodes (default w300) */
export function getTmdbStillUrl(stillPath, size = 'w300') {
  return getArtworkImageUrl(stillPath, { provider: 'tmdb', size })
}

/**
 * Get the best available image URL for a media item.
 * Prefers backdrop for wide formats, falls back to poster, then a default icon.
 *
 * For local MOVIE/SHOW items with a guid this routes through the
 * overlay-aware serving endpoint (``/api/overlays/serve/{guid}``) so
 * the browser receives a pre-rendered overlay on cache hit, transparently
 * falling back to the original poster URL on miss.
 */
export function getMediaImageUrl(
  mediaItem,
  { preferBackdrop = true, width = 'w780', fallback = '/icons/favicon-128x128.png' } = {},
) {
  if (!mediaItem) return fallback

  const hasPoster = mediaItem.poster_path || mediaItem.poster_url
  const useBackdrop = mediaItem.backdrop_path && (preferBackdrop || !hasPoster)
  if (hasPoster || useBackdrop) {
    const url = overlayServeUrl(mediaItem, useBackdrop ? 'BACKDROP' : 'POSTER')
    if (url) return url
  }

  if (mediaItem.cover_url) return getArtworkImageUrl(mediaItem.cover_url)
  if (mediaItem.poster_url) {
    return getArtworkImageUrl(mediaItem.poster_url, { provider: 'tmdb', size: 'w500' })
  }
  if (useBackdrop) {
    return getArtworkImageUrl(mediaItem.backdrop_path, { provider: 'tmdb', size: width })
  }
  if (mediaItem.poster_path) {
    return getArtworkImageUrl(mediaItem.poster_path, { provider: 'tmdb', size: 'w500' })
  }
  return fallback
}

// ─────────────────────────────────────────────────────────────────────────────
// Duration / Time formatting
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Format seconds into H:MM:SS or M:SS (player-style).
 * @param {number} seconds
 * @returns {string} e.g. "1:23:45" or "3:05"
 */
export function formatDuration(seconds) {
  if (!seconds && seconds !== 0) return '--:--'
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = Math.floor(seconds % 60)
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
  }
  return `${m}:${String(s).padStart(2, '0')}`
}

/**
 * Format time for player display. Alias for formatDuration with NaN guard.
 */
export function formatTime(seconds) {
  if (!seconds || !isFinite(seconds)) return '0:00'
  return formatDuration(seconds)
}

/**
 * Format runtime in minutes to "Xh Ym" (for movie/episode metadata).
 */
export function formatRuntime(minutes) {
  if (!minutes) return ''
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  if (h > 0) return `${h}h ${m}m`
  return `${m}m`
}

// ─────────────────────────────────────────────────────────────────────────────
// Date formatting
// ─────────────────────────────────────────────────────────────────────────────

export function settingsDateFormatter({ locale, t }) {
  return (value) => {
    if (!value) return t('settings.never')
    return new Date(value).toLocaleString(locale.value, { dateStyle: 'medium', timeStyle: 'short' })
  }
}

/**
 * Format date with time (e.g., "Jan 15, 2024, 14:30").
 */
export function formatDate(dateString, { locale = 'en-US', fallback = 'Unknown' } = {}) {
  if (!dateString) return fallback
  return new Date(dateString).toLocaleDateString(locale, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

/**
 * Format date without time (e.g., "January 15, 2024").
 */
export function formatAirDate(dateString, locale = 'en-US') {
  if (!dateString) return 'To be announced'
  return new Date(dateString).toLocaleDateString(locale, {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })
}

/**
 * Format date to year only.
 */
export function formatYear(dateString) {
  if (!dateString) return 'TBA'
  return new Date(dateString).getFullYear().toString()
}

// Keep the calendar year of the release, even when a timezone shift would change it.
export function mediaReleaseYear(item) {
  return String(item?.release_date || item?.first_air_date || item?.year || '').slice(0, 4)
}

/**
 * Format relative time (e.g., "2 hours ago", "3 days ago").
 */
export function formatRelativeTime(dateString, locale = 'en-US', style = 'long') {
  if (!dateString) return ''
  const diff = Date.now() - new Date(dateString).getTime()
  if (!Number.isFinite(diff)) return ''
  if (diff < 0) return formatRelativeDate(dateString, locale)
  const minutes = Math.round(diff / 60000)
  const hours = Math.round(diff / 3600000)
  const days = Math.round(diff / 86400000)
  if (days >= 7) return formatAirDate(dateString, locale)
  if (!minutes) {
    if (/^en\b/i.test(locale)) return 'just now'
    return new Intl.RelativeTimeFormat(locale, { numeric: 'auto' }).format(0, 'second')
  }
  const fmt = new Intl.RelativeTimeFormat(locale, { style })
  if (minutes < 60) return fmt.format(-minutes, 'minute')
  if (hours < 24) return fmt.format(-hours, 'hour')
  return fmt.format(-days, 'day')
}

/**
 * Format upcoming releases by local calendar day, including across DST changes.
 */
export function formatRelativeDate(dateString, locale = 'en') {
  if (!dateString) return ''
  const target = new Date(dateString)
  if (Number.isNaN(target.getTime())) return ''
  const day = (date) => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate())
  const days = (day(target) - day(new Date())) / 86400000
  const fmt = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' })
  if (days < 0) return formatRelativeTime(dateString, locale)
  if (days <= 7) return fmt.format(days, 'day')
  if (days <= 28) return fmt.format(Math.ceil(days / 7), 'week')
  return new Intl.RelativeTimeFormat(locale).format(Math.ceil(days / 30), 'month')
}

/**
 * Check if a date is in the future.
 */
export function isFutureDate(dateString) {
  if (!dateString) return false
  return new Date(dateString) > new Date()
}

// ─────────────────────────────────────────────────────────────────────────────
// File / size formatting
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Format file size in human-readable format (e.g., "1.5 GB").
 */
/**
 * Throughput for download/transfer rates ("3.4 MB/s"). Deliberately separate
 * from formatFileSize: a rate is per second and needs at least one decimal to
 * be useful while it is moving (KB/s for slow links, MB/s above 1 MiB/s).
 */
export function formatSpeed(bps) {
  const n = Number(bps) || 0
  if (n <= 0) return '-'
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB/s`
  if (n >= 1024) return `${(n / 1024).toFixed(0)} KB/s`
  return `${n} B/s`
}

export function formatFileSize(bytes, { maxDecimals = 2, decimal = false } = {}) {
  if (!bytes || bytes === 0) return '0 B'
  const k = decimal ? 1000 : 1024
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  const value = Number((bytes / Math.pow(k, i)).toFixed(maxDecimals))
  return `${value} ${sizes[i]}`
}

/**
 * Extract filename from file path.
 */
export function getFileName(filePath) {
  if (!filePath) return 'Unknown'
  const parts = filePath.split('/')
  return parts[parts.length - 1]
}

// ─────────────────────────────────────────────────────────────────────────────
// Episode title formatting
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Format an episode title with show name and S##E## label.
 */
export function formatEpisodeTitle({
  showTitle,
  seasonNumber,
  episodeNumber,
  episodeTitle,
  fallback = '',
  includeShow = true,
}) {
  if ((showTitle || !includeShow) && seasonNumber != null && episodeNumber != null) {
    const label = `S${String(seasonNumber).padStart(2, '0')}E${String(episodeNumber).padStart(2, '0')}`
    const prefix = includeShow ? `${showTitle} - ${label}` : label
    return episodeTitle ? `${prefix}: ${episodeTitle}` : prefix
  }
  return episodeTitle || fallback
}

// ─────────────────────────────────────────────────────────────────────────────
// Media item type detection
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Normalize a media type string to a singular lowercase form.
 * @param {object} item - Media item with media_type or type field
 * @returns {string} 'movie' | 'show' | 'game' | 'music' | 'book'
 */
export function getItemType(item) {
  if (item?.music_type)
    return item.music_type === 'track' ? 'song' : itemKind(item.music_type) || 'music'
  return itemKind(item?.media_type || item?.type) || 'movie'
}

function itemKind(value) {
  const type = String(value || '').toUpperCase()
  if (type === 'MOVIES' || type === 'MOVIE') return 'movie'
  if (['SHOWS', 'SHOW', 'SERIES', 'SEASONS', 'SEASON', 'EPISODES', 'EPISODE'].includes(type))
    return 'show'
  if (type === 'GAMES' || type === 'GAME') return 'game'
  if (type === 'ARTISTS' || type === 'ARTIST') return 'artist'
  if (type === 'ALBUMS' || type === 'ALBUM') return 'album'
  if (type === 'SONGS' || type === 'SONG') return 'song'
  if (type === 'MUSIC') return 'music'
  if (type === 'BOOKS' || type === 'BOOK') return 'book'
  if (['AUDIOBOOKS', 'AUDIOBOOK', 'AUDIOBOOK_CHAPTERS'].includes(type)) return 'book'
  return null
}

// Keep unknown types out of library rows even though a generic card uses the movie layout.
const libraryByKind = {
  movie: 'MOVIES',
  show: 'SHOWS',
  game: 'GAMES',
  book: 'BOOKS',
  music: 'MUSIC',
  artist: 'MUSIC',
  album: 'MUSIC',
  song: 'MUSIC',
}

export function isSquarePoster(type) {
  return libraryForType(type) === 'MUSIC'
}

export function libraryForType(type) {
  switch (String(type || '').toUpperCase()) {
    case 'AUTHOR':
    case 'AUTHORS':
      return 'BOOKS'
  }
  return libraryByKind[itemKind(type)] || null
}

// Library rows, queue entries and detail pages use different spellings for
// the same media. The player route always expects one of these five types.
const playbackByLibrary = {
  MOVIES: 'movie',
  SHOWS: 'episode',
  GAMES: 'game',
  MUSIC: 'music',
  BOOKS: 'book',
}

export function playbackTypeFor(type, fallback = 'movie') {
  return playbackByLibrary[libraryForType(type)] ?? fallback
}

export function itemsForLibrary(items, mediaType) {
  if (!mediaType) return items
  const library = libraryForType(mediaType)
  if (!library) return []
  return items.filter((entry) => {
    const item = entry?.media_item || entry
    return libraryForType(item?.media_type || item?.type || entry?.item_type) === library
  })
}

// ─────────────────────────────────────────────────────────────────────────────
// Rating helpers
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Format vote average to rating with star.
 */
export function formatRating(voteAverage) {
  if (!voteAverage) return 'N/A'
  return `${voteAverage.toFixed(1)} ★`
}

/**
 * Get Quasar color name based on vote average.
 */
export function getRatingColor(voteAverage) {
  if (!voteAverage) return 'grey'
  if (voteAverage >= 7) return 'positive'
  if (voteAverage >= 5) return 'warning'
  return 'negative'
}

// ─────────────────────────────────────────────────────────────────────────────
// Genre formatting
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Format genres array to comma-separated string.
 */
export function formatGenres(genres) {
  if (!genres || !genres.length) return ''
  return genres.map((genre) => genre.name || genre).join(', ')
}

export function formatEndTime(seconds, locale, now = Date.now()) {
  if (!Number.isFinite(seconds) || seconds < 0) return '--:--'
  return new Date(now + seconds * 1000).toLocaleTimeString(locale, {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}
