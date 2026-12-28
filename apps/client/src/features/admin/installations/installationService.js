import { api } from 'src/shared/api/client'

const base = '/api/coordinator/installations'
const path = (id) => base + '/' + encodeURIComponent(id)
const version = (job) => ({ attempt: job.attempt, version: job.version })

export async function listBuilds(game, offset, limit) {
  return (
    await api.get(base, { params: { game: game || undefined, active: !game, offset, limit } })
  ).data
}

export async function registerBuild(registration) {
  return (await api.post(base, registration, { timeout: 60000 })).data
}

export async function buildOptions() {
  return (await api.get(base + '/options')).data
}

export async function readBuild(id) {
  return (await api.get(path(id))).data
}

export async function readFiles(id, section, search, offset, limit) {
  return (await api.get(path(id) + '/files', { params: { section, search, offset, limit } })).data
}

export async function runAction(job, action, changes = {}) {
  const request = { ...changes, ...version(job), action, confirmed: true }
  return (await api.post(path(job.id) + '/actions', request, { timeout: 125000 })).data
}

export async function suggestBuild(job, signal) {
  return (await api.post(path(job.id) + '/suggest', version(job), { timeout: 95000, signal })).data
}

export async function setAutomatic(job, enabled) {
  await api.put(path(job.id) + '/automatic', { ...version(job), enabled })
}

export async function sessionTicket(job) {
  return (await api.post(path(job.id) + '/session', version(job))).data
}

export async function reviewImage(id) {
  return (await api.get(path(id) + '/screen', { responseType: 'blob' })).data
}

export function message(t, code) {
  if (typeof code !== 'string' || !/^[a-z_]+$/.test(code)) return t('common.actionFailed')
  const key = code.startsWith('assistant_')
    ? 'assistant.error.' + code.slice(10)
    : 'installations.errors.' + code
  const result = t(key)
  return result === key ? t('common.actionFailed') : result
}
