import { api } from 'src/shared/api/client'
import { getPositionHistory } from './userMediaService'
import { downloadPosition, offlineItem, offlineItems, rememberPosition } from './offlineLibrary'

export async function getContinueWatching(params = {}) {
  const response = await api.get('/api/viewing-history/continue-watching', { params })
  return response.data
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
  const response = await api.post(`/api/acquisition/item/${mediaUuid}/issues`, payload)
  return response.data
}

export async function getBookViewingHistory(mediaGuid) {
  const position = await getPositionHistory(mediaGuid, 'book')
  return { items: position ? [position] : [] }
}

function positionPayload(item, position) {
  const payload = {
    content_type: item.type,
    content_guid: item.guid,
    progress_seconds: position.progress_seconds || 0,
    duration_seconds: position.duration_seconds || 0,
  }
  if (item.type === 'book') {
    payload.progress_percentage = position.progress_percentage
    payload.extra_data = JSON.stringify({
      cfi: position.reading_cfi,
      marks: position.reading_marks || [],
    })
  }
  return payload
}

async function uploadPosition(item, signal) {
  const { guid, key } = item
  const position = downloadPosition(item)
  const current = () => {
    const copy = offlineItem(guid)
    return copy?.key === key && downloadPosition(copy)?.pending === position.pending
  }
  if (!position?.pending || !current() || signal?.aborted) return
  const { data } = await api.post('/api/viewing-history', positionPayload(item, position), {
    signal,
  })
  if (!signal?.aborted && current()) {
    const saved = {
      ...position,
      last_watched_at: data?.last_watched_at || position.last_watched_at,
    }
    delete saved.pending
    rememberPosition(guid, key, saved)
  }
  return data
}

export async function syncOfflinePositions(signal) {
  let failure
  for (const item of offlineItems()) {
    if (signal.aborted) return
    const position = downloadPosition(item)
    if (!position?.pending) continue
    try {
      const latest = await getPositionHistory(item.guid, item.type, { signal, syncing: true })
      if (latest?.pending === position.pending) await uploadPosition(item, signal)
    } catch (error) {
      if (!error.response) throw error
      // A revoked title must not prevent syncing the rest of the library.
      failure = error
    }
  }
  if (failure) throw failure
}

export async function saveViewingHistory(payload) {
  if (payload.content_type === 'book' && payload.extra_data) {
    const guid = payload.content_guid
    const item = offlineItem(guid)
    if (item?.type === 'book') {
      const { cfi, marks } = JSON.parse(payload.extra_data)
      rememberPosition(guid, item.key, {
        reading_cfi: cfi,
        reading_marks: marks || [],
        progress_percentage: payload.progress_percentage,
        last_watched_at: new Date().toISOString(),
        pending: crypto.randomUUID(),
      })
      if (!navigator.onLine) return
      return uploadPosition(offlineItem(guid))
    }
  }
  const response = await api.post('/api/viewing-history', payload)
  return response.data
}

export async function getMyDevices(params = {}) {
  const response = await api.get('/api/devices/me', { params })
  return response.data
}

export async function discoverCastTargets(params = {}, signal) {
  const response = await api.get('/api/cast/discover', { params, signal, timeout: 8000 })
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
