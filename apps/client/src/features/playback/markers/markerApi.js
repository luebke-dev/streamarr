import { api } from 'src/shared/api/client'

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
