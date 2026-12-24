import { getTmdbImageUrl } from 'src/shared/composables/useMediaFormatters'
import { getServerUrl } from 'src/platform/authStorage'

export function serverQualities(options, maxResolution) {
  const max = { '4k': 2160, '1080p': 1080, '720p': 720, '480p': 480 }[maxResolution] || 2160
  return options.filter(
    (o) => o.source === 'transcode' && o.is_available && o.height > 0 && o.height <= max,
  )
}

// Only reduce quality during recovery. Never interrupt healthy playback to
// probe a higher resolution or replace an explicit user selection.
export function recoveryQuality(options, selected, currentHeight) {
  if (selected || !currentHeight) return null
  return options.reduce(
    (best, option) =>
      option.height < currentHeight && option.height > (best?.height || 0) ? option : best,
    null,
  )
}

export function previewManifest(manifest, session, server) {
  if (!session || !manifest?.ready || manifest.session_id !== session) return null
  if (!Array.isArray(manifest.sprites)) return null
  const { columns, rows, interval_seconds } = manifest
  const prefix = '/api/stream/' + session + '/trickplay/'
  const urls = manifest.sprites.map((sprite) => {
    const url = sprite?.url
    return typeof url === 'string' && url.startsWith(prefix) ? server + url : ''
  })
  return { columns, rows, interval_seconds, urls }
}

export function playbackExtras(itemGuid, session, manifest, options, selected, next) {
  const server = getServerUrl(window.location.origin).replace(/\/+$/, '')
  const number =
    next?.season_number != null && next?.sequence_number != null
      ? 'S' + next.season_number + 'E' + next.sequence_number
      : ''
  const image = next?.poster_path && getTmdbImageUrl(next.poster_path, 'w300')
  return {
    itemGuid,
    manifest: previewManifest(manifest, session, server),
    qualities: ['Automatisch', ...options.map((o) => o.label)],
    selected,
    nextTitle: next?.guid ? [number, next.title].filter(Boolean).join(' · ') : '',
    nextImage: image?.startsWith('/api/')
      ? server + image
      : image?.startsWith('https://image.tmdb.org/') || image?.startsWith(server + '/')
        ? image
        : '',
  }
}
