import { api } from 'src/shared/api/client'
import { cachedApiPost } from 'src/shared/api/cachedRequests'

const endpoint = '/api/search/'

// Interactive searches must honour cancellation. Home rows may reuse cached hits.
export async function searchMedia(payload, { signal, staleMinutes } = {}) {
  if (!staleMinutes) {
    const result = signal
      ? await api.post(endpoint, payload, { signal })
      : await api.post(endpoint, payload)
    return result.data
  }
  const result = await cachedApiPost(
    endpoint,
    payload,
    {},
    { ttlMs: 2 * 60_000, staleTtlMs: staleMinutes * 60_000 },
  )
  return result.data
}

export async function getFilters(signal) {
  const { data } = await api.get('/api/filters', { signal })
  return data || {}
}

export async function getGenresWithItems(params = {}) {
  const response = await api.get('/api/genres/with-items', { params })
  return response.data
}

export async function getGenres(params = {}) {
  const response = await api.get('/api/genres', { params })
  return response.data
}
