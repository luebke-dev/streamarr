import { libraryForType } from 'src/shared/composables/useMediaFormatters'
import { searchMedia } from './searchApi'

const sections = {
  musicbrainz_artist: 'ARTISTS',
  musicbrainz_album: 'ALBUMS',
  musicbrainz_track: 'SONGS',
}

export function isMusicCategory(type) {
  return libraryForType(type) === 'MUSIC'
}

export function missingMusic(response) {
  return response?.partial
    ? [...new Set((response.errors || []).filter((key) => Object.hasOwn(sections, key)))]
    : []
}

// A fast response costs one request. For a slow provider, show playable hits
// from the existing permission-filtered local search until the catalog arrives.
export async function searchWithPreview(payload, signal, showLocal) {
  if (
    !payload.query ||
    payload.page !== 1 ||
    payload.availability ||
    !isMusicCategory(payload.media_type)
  ) {
    return searchMedia(payload, { signal })
  }
  let waiting = true
  const timer = setTimeout(async () => {
    if (signal.aborted) return
    try {
      const result = await searchMedia({ ...payload, availability: 'local' }, { signal })
      if (waiting && !signal.aborted && result?.hits?.length) showLocal(result)
    } catch {
      // The main request owns error reporting.
    }
  }, 450)
  try {
    return await searchMedia(payload, { signal })
  } finally {
    waiting = false
    clearTimeout(timer)
  }
}

// Recover only the unavailable sections of an explicit music search. Never
// convert a general search into a provider opt-in. The server owns rate limits.
export function recoverMusic(payload, missing, signal, onResult, onDone) {
  const timer = setTimeout(async () => {
    let incomplete = false
    for (const section of missing) {
      if (signal.aborted) return
      try {
        const response = await searchMedia(
          { ...payload, media_type: sections[section] },
          { signal },
        )
        if (signal.aborted) return
        if (!response || missingMusic(response).length) incomplete = true
        if (response?.hits?.length) onResult(response.hits)
      } catch {
        incomplete = true
      }
    }
    if (!signal.aborted) onDone(incomplete)
  }, 3000)
  signal.addEventListener('abort', () => clearTimeout(timer), { once: true })
}
