import { api } from 'src/shared/api/client'

// --- Sessions ---

export async function getSessions() {
  const response = await api.get('/api/sessions')
  return response.data
}

export async function getActivePlaybacks() {
  const { data } = await api.get('/api/sessions/active', { params: { include_parked: true } })
  return data
}

export async function stopActivePlayback({ kind, session_id, parked }) {
  return api.delete(`/api/sessions/active/${kind}/${encodeURIComponent(session_id)}`, {
    params: parked ? { parked: true } : {},
  })
}

export async function cleanupSessions() {
  const response = await api.post('/api/sessions/cleanup')
  return response.data
}

export async function getSessionLogs(sessionId, params = {}) {
  const response = await api.get(`/api/sessions/${sessionId}/logs`, { params })
  return response.data
}

export async function getActivityLogs(params = {}) {
  const response = await api.get('/api/activity-logs', { params })
  return response.data
}

// --- Watch parties (admin) ---

export async function getAdminParties() {
  const response = await api.get('/api/parties/admin/all')
  return response.data
}

export async function endAdminParty(guid) {
  const response = await api.delete(`/api/parties/admin/${guid}`)
  return response.data
}

// --- Tasks ---

export async function getTasks() {
  const response = await api.get('/api/tasks')
  return response.data
}

export async function runTask(taskId) {
  const response = await api.post(`/api/tasks/${taskId}/run`)
  return response.data
}

export async function getTaskHistory(params = {}, signal) {
  const response = await api.get('/api/tasks/history', { params, signal })
  return response.data
}

export async function getTaskRun(runId) {
  const response = await api.get(`/api/tasks/history/${runId}`)
  return response.data
}

// --- Settings ---

export async function getSystemSettings() {
  return (await api.get('/api/settings/system')).data
}

export async function saveSystemSettings(changes) {
  return (await api.put('/api/settings/system', changes)).data
}

export async function getFavoritesSettings() {
  const response = await api.get('/api/settings/favorites')
  return response.data
}

export async function saveFavoritesSettings(payload) {
  const response = await api.put('/api/settings/favorites', payload)
  return response.data
}

export async function getAutomationSettings() {
  const response = await api.get('/api/settings/automation')
  return response.data
}

export async function saveAutomationSettings(payload) {
  const response = await api.put('/api/settings/automation', payload)
  return response.data
}

export async function getOidcSettings() {
  const response = await api.get('/api/settings/oidc')
  return response.data
}

export async function saveOidcSettings(payload) {
  const response = await api.put('/api/settings/oidc', payload)
  return response.data
}

export async function getPermissionDefaults() {
  const response = await api.get('/api/settings/permissions')
  return response.data
}

export async function savePermissionDefaults(payload) {
  const response = await api.put('/api/settings/permissions', payload)
  return response.data
}

// --- Backups ---

export async function getSettingsBackup() {
  const response = await api.get('/api/backups/settings')
  return response.data
}

export async function getDatabaseBackup() {
  const response = await api.get('/api/backups/database')
  return response.data
}

export async function restoreDatabaseBackup(payload) {
  const response = await api.post('/api/backups/database/restore', payload)
  return response.data
}

export async function restoreSettingsBackup(payload) {
  const response = await api.post('/api/backups/settings/restore', payload)
  return response.data
}

export function controlPlayer(id, command, text) {
  return api.post('/api/sessions/active/player/' + encodeURIComponent(id), { command, text })
}

export async function playbackScene(id, signal, pip = false) {
  const { data } = await api.get(
    `/api/sessions/active/${pip ? 'pip' : 'player'}/${encodeURIComponent(id)}/scene`,
    { signal, responseType: 'blob' },
  )
  return data?.type === 'image/jpeg' && data.size ? URL.createObjectURL(data) : null
}

export function messageGame(id, text) {
  return api.post('/api/sessions/active/game/' + encodeURIComponent(id) + '/message', { text })
}

export async function getSystemMonitor({ latest = false } = {}) {
  const { data } = await api.get('/api/system/monitor', {
    timeout: latest ? 5000 : 10000,
    params: latest ? { latest: true } : undefined,
  })
  return data
}

export async function getRunningTasks() {
  const { data } = await api.get('/api/tasks/running')
  return data
}

export function stopRunningTask(runId) {
  return api.post('/api/tasks/running/' + encodeURIComponent(runId) + '/stop')
}
