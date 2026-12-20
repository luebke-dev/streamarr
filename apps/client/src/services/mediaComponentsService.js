import { api } from 'boot/axios'

export async function getContinueWatching(params = {}) {
  const response = await api.get('/api/viewing-history/continue-watching', { params })
  return response.data
}

export async function getRecommendationPreference(guid) {
  return (await api.get(`/api/media/${guid}/recommendation`)).data
}

export async function setRecommendationPreference(guid, hidden) {
  return (await api.put(`/api/media/${guid}/recommendation`, null, { params: { hidden } })).data
}

export async function getSimilarMedia(guid, limit, signal) {
  const response = await api.get(`/api/media/${guid}/similar`, {
    params: { limit },
    signal,
  })
  return response.data
}

export async function reportPlaybackProblem(mediaUuid, payload) {
  const response = await api.post(`/api/play/${mediaUuid}/report-problem`, payload)
  return response.data
}

export async function getBookViewingHistory(mediaGuid) {
  const { offlineItem, rememberBookPosition } = await import('./offlineLibrary')
  const item = offlineItem(mediaGuid)
  const local = item?.reading
  try {
    if (!navigator.onLine && local) return { items: [local] }
    const { data } = await api.get('/api/viewing-history', {
      params: { content_type: 'book', content_guid: mediaGuid },
    })
    if (item && offlineItem(mediaGuid)?.key === item.key) {
      const latest = offlineItem(mediaGuid)?.reading
      if (latest?.pending && latest.pending !== local?.pending) return { items: [latest] }
      const remote = data.items?.[0]
      if (
        local &&
        (!remote || Date.parse(local.last_watched_at) > Date.parse(remote.last_watched_at))
      )
        return { items: [local] }
      if (remote?.reading_cfi)
        rememberBookPosition(mediaGuid, {
          reading_cfi: remote.reading_cfi,
          reading_marks: remote.reading_marks,
          progress_percentage: remote.progress_percentage,
          last_watched_at: remote.last_watched_at,
        })
    }
    return data
  } catch (error) {
    if (local && !error.response && offlineItem(mediaGuid)?.key === item.key)
      return { items: [local] }
    throw error
  }
}

function readingPayload(guid, reading) {
  return {
    content_type: 'book',
    content_guid: guid,
    progress_seconds: 0,
    duration_seconds: 0,
    progress_percentage: reading.progress_percentage,
    extra_data: JSON.stringify({ cfi: reading.reading_cfi, marks: reading.reading_marks || [] }),
  }
}

async function uploadReading(library, item, signal) {
  const { guid, reading, key } = item
  const current = () => {
    const copy = library.offlineItem(guid)
    return copy?.key === key && copy.reading?.pending === reading.pending
  }
  if (!current() || signal?.aborted) return
  const { data } = await api.post('/api/viewing-history', readingPayload(guid, reading), { signal })
  if (current()) {
    const saved = { ...reading, last_watched_at: data?.last_watched_at || reading.last_watched_at }
    delete saved.pending
    library.rememberBookPosition(guid, saved)
  }
  return data
}

export async function syncBookPositions(signal) {
  const library = await import('./offlineLibrary')
  for (const item of library.offlineItems()) {
    if (signal.aborted) return
    if (!item.reading?.pending) continue
    // Reuse the reader's server/local timestamp comparison before retrying.
    const { items } = await getBookViewingHistory(item.guid)
    if (items?.[0]?.pending === item.reading.pending) await uploadReading(library, item, signal)
  }
}

export async function saveViewingHistory(payload) {
  if (payload.content_type === 'book' && payload.extra_data) {
    const library = await import('./offlineLibrary')
    const guid = payload.content_guid
    if (library.offlineItem(guid)?.type === 'book') {
      const { cfi, marks } = JSON.parse(payload.extra_data)
      library.rememberBookPosition(guid, {
        reading_cfi: cfi,
        reading_marks: marks,
        progress_percentage: payload.progress_percentage,
        last_watched_at: new Date().toISOString(),
        pending: crypto.randomUUID(),
      })
      if (!navigator.onLine) return
      return uploadReading(library, library.offlineItem(guid))
    }
  }
  const response = await api.post('/api/viewing-history', payload)
  return response.data
}

export async function getMyDevices(params = {}) {
  const response = await api.get('/api/devices/me', { params })
  return response.data
}

export async function discoverCastTargets(params = {}) {
  const response = await api.get('/api/cast/discover', { params })
  return response.data
}

export async function playerMarkers(id, signal, analyze = false) {
  const { data } = await api.get('/api/media/' + encodeURIComponent(id) + '/markers', {
    signal,
    params: analyze ? { analyze: true } : undefined,
  })
  return data
}

export async function getAllMarkers(mediaId) {
  const response = await api.get(`/api/media/${mediaId}/markers/all`)
  return response.data
}

export async function updateMarker(markerGuid, payload) {
  const response = await api.put(`/api/media/markers/${markerGuid}`, payload)
  return response.data
}

export async function createMarker(mediaId, payload) {
  const response = await api.post(`/api/media/${mediaId}/markers`, payload)
  return response.data
}

export async function deleteMarker(markerGuid) {
  const response = await api.delete(`/api/media/markers/${markerGuid}`)
  return response.data
}

export async function detectMarkers(endpoint) {
  const response = await api.post(endpoint)
  return response.data
}

export async function searchMedia(payload) {
  const response = await api.post('/api/search/', payload)
  return response.data
}

export async function getGenresWithItems(params = {}) {
  const response = await api.get('/api/genres/with-items', { params })
  return response.data
}

export async function getGenres(params = {}) {
  const response = await api.get('/api/genres', { params })
  return response.data
}

export async function getShowResume(showGuid) {
  const response = await api.get(`/api/media/shows/${showGuid}/resume`)
  return response.data
}

export async function getPlatforms() {
  const response = await api.get('/api/platforms')
  return response.data
}

export async function getGamesLibraryConfig() {
  const response = await api.get('/api/libraries/games/config')
  return response.data
}
