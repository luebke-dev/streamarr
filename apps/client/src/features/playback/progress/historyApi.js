import { api } from 'src/shared/api/client'
import {
  downloadPosition,
  offlineItem,
  offlineItems,
  rememberPosition,
} from 'src/features/downloads/offlineLibrary'

export async function getContinueWatching(params = {}) {
  const response = await api.get('/api/viewing-history/continue-watching', { params })
  return response.data
}

export async function getShowResume(showGuid) {
  const response = await api.get(`/api/media/shows/${showGuid}/resume`)
  return response.data
}

export async function getViewingHistory(params, signal) {
  const response = await api.get('/api/viewing-history', { params, signal })
  return response.data
}

// Persist only resume fields, never metadata, URLs or access tokens from a history response.
function savedPosition(row, type) {
  const { last_watched_at, progress_percentage } = row
  const position = { last_watched_at, progress_percentage }
  if (type === 'book') {
    if (!row.reading_cfi) return
    return { ...position, reading_cfi: row.reading_cfi, reading_marks: row.reading_marks }
  }
  const { progress_seconds, duration_seconds, is_completed } = row
  return { ...position, progress_seconds, duration_seconds, is_completed }
}

export async function getPositionHistory(guid, contentType, { localOnly, signal, syncing } = {}) {
  const item = offlineItem(guid)
  const key = item && (!contentType || item.type === contentType) ? item.key : null
  const local = key && downloadPosition(item)
  if (localOnly || (!navigator.onLine && key && !syncing)) return local || null
  const current = () => {
    const copy = offlineItem(guid)
    return key && copy?.key === key ? copy : null
  }
  let result
  try {
    result = await getViewingHistory(
      { content_guid: guid, content_type: contentType, current_only: true, per_page: 1 },
      signal,
    )
  } catch (error) {
    const cached = current()
    if (!syncing && !signal?.aborted && cached && (!error.response || error.response.status >= 500))
      return downloadPosition(cached) ?? null
    throw error
  }
  const row = result.items?.[0]
  if (signal?.aborted || (row?.media_item?.guid && row.media_item.guid !== guid)) return null
  if (!key) return row ?? null
  const copy = current()
  if (!copy) return null
  const latest = downloadPosition(copy)
  if (latest?.pending && latest.pending !== local?.pending) return latest
  if (
    local &&
    ((!row && local.pending) ||
      Date.parse(local.last_watched_at) > Date.parse(row?.last_watched_at))
  )
    return local
  const position = row && savedPosition(row, copy.type)
  if (!row || position) {
    try {
      rememberPosition(guid, key, position)
    } catch {
      // Local storage may be full. The server position is still usable.
    }
  }
  return row ?? null
}

// The main player and game companion use the same end-of-video rule.
export async function getPlaybackResume(guid, contentType, options) {
  const row = await getPositionHistory(guid, contentType, options)
  if (!row) return null
  const seconds = Number(row.progress_seconds || 0)
  const duration = Number(row.duration_seconds || 0)
  const percentage = row.progress_percentage ?? (seconds / duration) * 100
  const nearEnd = duration > 0 && (seconds >= duration - 10 || percentage >= 95)
  return { ...row, progress_seconds: row.is_completed || nearEnd ? 0 : seconds }
}

export async function deleteViewingHistoryItem(guid) {
  const response = await api.delete(`/api/viewing-history/${guid}`)
  return response.data
}

function positionPayload(item, position) {
  const payload = {
    content_type: item.type,
    content_guid: item.guid,
    progress_seconds: position.progress_seconds || 0,
    duration_seconds: position.duration_seconds || 0,
  }
  if (item.type === 'music') {
    payload.song_guid = item.guid
    payload.playback_id = position.playback_id
    payload.from_start = position.from_start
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

async function uploadPosition(item, signal, live) {
  const { guid, key } = item
  const position = downloadPosition(item)
  const current = () => {
    const copy = offlineItem(guid)
    return copy?.key === key && downloadPosition(copy)?.pending === position.pending
  }
  if (!position?.pending || !current() || signal?.aborted) return
  const payload = positionPayload(item, position)
  // Replaying an offline checkpoint is not a new playback session.
  if (live?.telemetry) {
    payload.telemetry = live.telemetry
    payload.event_name = live.event_name
    payload.progress_seconds = live.progress_seconds ?? payload.progress_seconds
  }
  const data = await writePosition(payload, signal)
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
  if (payload.content_type === 'music' && payload.song_guid) {
    const item = offlineItem(payload.song_guid)
    if (item?.type === 'music') {
      const { progress_seconds, duration_seconds, playback_id, from_start } = payload
      rememberPosition(item.guid, item.key, {
        progress_seconds,
        duration_seconds,
        playback_id,
        from_start,
        is_completed: progress_seconds >= duration_seconds,
        last_watched_at: new Date().toISOString(),
        pending: crypto.randomUUID(),
      })
      if (!navigator.onLine) return
      return uploadPosition(offlineItem(item.guid), undefined, payload)
    }
  }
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
      return uploadPosition(offlineItem(guid), undefined, payload)
    }
  }
  return writePosition(payload)
}

async function writePosition(payload, signal) {
  const endpoint = '/api/viewing-history'
  const response = signal
    ? await api.post(endpoint, payload, { signal })
    : await api.post(endpoint, payload)
  return response.data
}
