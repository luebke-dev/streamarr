import { api } from 'boot/axios'

// --- Downloads ---

export async function listDownloads(limit) {
  const response = await api.get('/api/downloads', { params: { limit } })
  return response.data
}

export async function getDownloadOverview(limit) {
  const response = await api.get('/api/downloads/overview', { params: { limit } })
  return response.data
}

export async function pauseDownloadQueue() {
  const response = await api.post('/api/downloads/control/pause')
  return response.data
}

export async function resumeDownloadQueue() {
  const response = await api.post('/api/downloads/control/resume')
  return response.data
}

export async function setDownloadSpeedLimit(kbps) {
  const response = await api.post('/api/downloads/control/speedlimit', {
    kbps: kbps || null,
  })
  return response.data
}

export async function setDownloadPaused(guid, pause) {
  const response = await api.post(`/api/downloads/${guid}/${pause ? 'pause' : 'resume'}`)
  return response.data
}

export async function deleteDownload(guid) {
  const response = await api.delete(`/api/downloads/${guid}`)
  return response.data
}

// --- Downloaders ---

export async function listDownloaders() {
  const response = await api.get('/api/downloaders')
  return response.data
}

export async function discoverInternalDownloaders() {
  const response = await api.get('/api/downloaders/internal')
  return response.data
}

export async function getDownloaderTypes() {
  const response = await api.get('/api/downloaders/types')
  return response.data
}

export async function createDownloader(payload) {
  const response = await api.post('/api/downloaders', payload)
  return response.data
}

export async function updateDownloader(guid, payload) {
  const response = await api.put(`/api/downloaders/${guid}`, payload)
  return response.data
}

export async function deleteDownloader(guid) {
  const response = await api.delete(`/api/downloaders/${guid}`)
  return response.data
}

// --- Indexers ---

export async function listIndexers() {
  const response = await api.get('/api/indexers')
  return response.data
}

export async function getIndexer(guid) {
  const response = await api.get(`/api/indexers/${guid}`)
  return response.data
}

export async function fetchIndexerCaps(payload) {
  const response = await api.post('/api/indexers/caps', payload)
  return response.data
}

export async function createIndexer(payload) {
  const response = await api.post('/api/indexers/', payload)
  return response.data
}

export async function updateIndexer(guid, payload) {
  const response = await api.put(`/api/indexers/${guid}`, payload)
  return response.data
}

export async function deleteIndexer(guid) {
  const response = await api.delete(`/api/indexers/${guid}`)
  return response.data
}

// --- Admin dashboard aggregates ---

export async function getSystemSettings() {
  const response = await api.get('/api/settings/system')
  return response.data
}

export async function getStorageOverview() {
  const response = await api.get('/api/settings/storage/overview', { timeout: 120000 })
  return response.data
}

export async function getDashboardSummary() {
  const response = await api.get('/api/settings/dashboard')
  return response.data
}

export async function getOnlineUsers() {
  const response = await api.get('/api/users/online')
  return response.data
}

export async function listSessions() {
  const response = await api.get('/api/sessions', { params: { active_only: true } })
  return response.data
}

export async function listLibraries(params) {
  const response = await api.get('/api/libraries', { params })
  return response.data
}

export async function savePublicUrl(app_url) {
  return (await api.put('/api/settings/system', { app_url })).data
}

export async function getUsenetProvider() {
  return (await api.get('/api/downloaders/internal/usenet')).data
}

export async function saveUsenetProvider(payload) {
  return (await api.put('/api/downloaders/internal/usenet', payload)).data
}
