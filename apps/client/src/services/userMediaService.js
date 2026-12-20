import { api } from 'boot/axios'
import { cachedApiGet, invalidateApiCache } from 'src/composables/useApiResponseCache'
import { metadataPolicy } from 'src/composables/useUnifiedMedia'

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

export async function deleteViewingHistoryItem(guid) {
  const response = await api.delete(`/api/viewing-history/${guid}`)
  return response.data
}

// --- Users ---
export async function deleteUser(guid) {
  const response = await api.delete(`/api/users/${guid}`)
  return response.data
}
