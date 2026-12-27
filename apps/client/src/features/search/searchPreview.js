import { isMusicCategory } from './musicSearch'
import { searchMedia } from './searchApi'
import { PANEL_FILTER_KEYS, isEmptyFilterValue } from './searchOptions'

// Keep one authoritative search. Only consult the local catalog if neither
// a provider preview nor the final response has arrived after a short wait.
export async function searchWithPreview(payload, signal, show) {
  if (signal.aborted) return
  // Providers cannot honor catalog filters such as a genre ID or a user's favorites.
  // Keep the filters when refining a row with text and when loading further pages.
  if (payload.query && PANEL_FILTER_KEYS.some((key) => !isEmptyFilterValue(payload[key]))) {
    return searchMedia(payload, { signal, localOnly: true })
  }
  if (!payload.query || payload.page !== 1) {
    return searchMedia(payload, { signal })
  }
  const local = new AbortController()
  const timer = setTimeout(async () => {
    const request = { ...payload, per_page: 12, with_facets: false }
    if (isMusicCategory(payload.media_type)) request.availability = 'local'
    try {
      const result = await searchMedia(request, { localOnly: true, signal: local.signal })
      if (!local.signal.aborted && result?.hits?.length) show(result)
    } catch {
      // The authoritative request handles errors.
    }
  }, 230)
  function stopLocal() {
    clearTimeout(timer)
    local.abort()
  }
  signal.addEventListener('abort', stopLocal, { once: true })
  try {
    return await searchMedia(payload, {
      signal,
      onPreview(result) {
        stopLocal()
        if (!signal.aborted) show(result)
      },
    })
  } finally {
    stopLocal()
    signal.removeEventListener('abort', stopLocal)
  }
}
