/**
 * Overlay-aware poster URL helpers.
 *
 * For local MediaItems of type MOVIES/SHOWS we point the browser at the
 * overlay-serving endpoint, which returns a pre-rendered overlay on
 * cache hit and the original artwork on miss. For any
 * other media type or external item (search results without a local
 * guid), the caller's existing TMDB / artwork resolution should kick
 * in via the ``fallback`` argument.
 */

export function isMediaGuid(guid) {
  return typeof guid === 'string' && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(guid)
}

// Keep portrait artwork separate from wide screenshots, including in cached previews.
export function posterPath(item) {
  return item?.poster_url || item?.poster_path || item?.cover_url
}

export function localMediaGuid(item) {
  if (!item) return null
  return (
    item.media_item_guid || item.guid || ((item.source === 'local' || item.in_library) && item.id)
  )
}

/**
 * @param {object|null|undefined} item — media item with optional ``guid`` and ``media_type``.
 * @returns {string|null} serve URL when applicable, else null.
 */
export function overlayServeUrl(item, target = 'POSTER') {
  if (!item) return null
  const type = (item.media_type || item.type || '').toUpperCase()
  if (!['MOVIES', 'MOVIE', 'SHOWS', 'SHOW'].includes(type)) return null
  const guid = localMediaGuid(item)
  if (!guid) return null
  const revision = item.updated_at || item.last_metadata_updated_at
  const version = revision ? '&v=' + encodeURIComponent(revision) : ''
  return `/api/overlays/serve/${encodeURIComponent(guid)}?target=${encodeURIComponent(target)}${version}`
}

/**
 * Combined resolver: overlay URL when applicable, else the supplied fallback.
 *
 * Pattern:
 *   const url = posterUrl(item, () => getTmdbImageUrl(item.poster_path, 'w300'))
 */
export function posterUrl(item, fallback) {
  const overlay = overlayServeUrl(item, 'POSTER')
  if (overlay) return overlay
  if (typeof fallback === 'function') return fallback()
  return fallback ?? null
}

/** Same but for backdrops. */
export function backdropUrl(item, fallback) {
  const overlay = overlayServeUrl(item, 'BACKDROP')
  if (overlay) return overlay
  if (typeof fallback === 'function') return fallback()
  return fallback ?? null
}

// Episode stills stay intact in wide previews. Portrait slots use the series.
export function historyPosterUrl(row) {
  const media = row?.media_item
  const show = row?.show_guid || media?.show_guid
  return overlayServeUrl(show ? { guid: show, media_type: 'SHOWS' } : media)
}
