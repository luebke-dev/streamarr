import { api } from 'src/shared/api/client'

// Game-runtimes (container-profile) admin API. Kept in the services layer so
// components don't import the HTTP client directly (see eslint.config.js — the
// data layer is the one place allowed to talk to axios). A "runtime" is a
// global ContainerProfile: the Docker image + Coordinator runtime_profile +
// shared env + persistent-state scope a game launches with.

/** List all game runtimes, ordered by name. */
export async function listRuntimes() {
  const response = await api.get('/api/game-runtimes')
  return response.data
}

export async function launcherPresets() {
  return (await api.get('/api/game-runtimes/launcher-presets')).data
}

const firmwareUrl = '/api/game-runtimes/firmware'

export async function getFirmware() {
  return (await api.get(firmwareUrl)).data
}

export function uploadFirmware(platform, path, file, revision, onUploadProgress) {
  const headers = { 'Content-Type': 'application/octet-stream' }
  if (revision) headers['If-Match'] = revision
  return api.put(firmwareUrl + '/' + encodeURIComponent(platform), file, {
    params: { path },
    headers,
    onUploadProgress,
    timeout: 15 * 60 * 1000,
  })
}

/** Create a new runtime. */
export async function createRuntime(payload) {
  const response = await api.post('/api/game-runtimes', payload)
  return response.data
}

/** Update an existing runtime. */
export async function updateRuntime(guid, payload) {
  const response = await api.put(`/api/game-runtimes/${guid}`, payload)
  return response.data
}

/** Delete a runtime (builtins are rejected by the backend). */
export function removeRuntime(guid) {
  return api.delete(`/api/game-runtimes/${guid}`)
}

export async function getInactivitySettings() {
  return (await api.get('/api/coordinator/inactivity')).data
}

export async function saveInactivitySettings(settings) {
  return (await api.put('/api/coordinator/inactivity', settings)).data
}

const hostsUrl = '/api/computing/hosts'

export async function listRunnerHosts() {
  return (await api.get(hostsUrl)).data
}

export async function addRunnerHost(settings) {
  return (await api.post(hostsUrl, settings)).data
}

export async function updateRunnerHost(policy) {
  return (await api.put(`${hostsUrl}/${policy.id}`, policy)).data
}

export function removeRunnerHost(id) {
  return api.delete(`${hostsUrl}/${id}`)
}

function runnerOptions(host) {
  return host && host !== 'default' ? { params: { host } } : {}
}

export async function getRunnerInventory(host) {
  return (await api.get('/api/game-runtimes/inventory', runnerOptions(host))).data
}

export async function saveRunnerSettings(settings, host) {
  return (await api.put('/api/game-runtimes/settings', settings, runnerOptions(host))).data
}

export async function getLastGameAudit(signal) {
  return (await api.get('/api/game-runtimes/audit', { signal })).data
}

export async function inspectGameLibrary(verify, signal) {
  return (
    await api.post('/api/game-runtimes/audit', null, { params: { verify }, timeout: 95000, signal })
  ).data
}
