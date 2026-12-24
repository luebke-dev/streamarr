import { api } from 'src/shared/api/client'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { invalidateApiCache } from 'src/shared/api/responseCache'
import { metadataPolicy } from 'src/features/library/mediaApi'
import {
  downloadPosition,
  offlineItem,
  rememberPosition,
} from 'src/features/downloads/offlineLibrary'

// --- Persons ---
export async function getPerson(guid, { autoImport = true } = {}) {
  const config = autoImport ? {} : { params: { auto_import: false } }
  const response = await cachedApiGet(`/api/persons/${guid}`, config, metadataPolicy)
  return response.data
}

export async function getPersonCredits(guid) {
  const response = await cachedApiGet(`/api/persons/${guid}/credits`, {}, metadataPolicy)
  return response.data
}

// The profile and its credits share one cache prefix. Refresh both on import.
export function invalidatePerson(guid) {
  return invalidateApiCache(`/api/persons/${guid}`)
}

export async function importPersonFilmography(guid) {
  const response = await api.post(`/api/persons/${guid}/import-filmography?force=true`)
  await invalidatePerson(guid)
  return response.data
}

// --- Media list / page layouts ---
// Returns the full axios response to mirror cachedApiGet's return shape, since
// callers read `response.data`. Extra args (cache options) are ignored, matching
// the previous `api.get` usage.
export function fetchPageLayoutViaApi(url, config) {
  return api.get(url, config)
}

export async function searchGamesIgdb(query) {
  const response = await api.post('/api/games/search-igdb', { query })
  return response.data
}

// --- Viewing history ---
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
      { content_guid: guid, content_type: contentType, per_page: 1 },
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
