import { api } from 'src/shared/api/client'

const base = '/api/assistant'
const jobs = base + '/translations'

// A vision check and a sample run take two separate inference requests.
function validationTimeout(config) {
  return {
    timeout:
      10000 + 1000 * (config.translation.timeout_seconds + 2 * config.installation.timeout_seconds),
  }
}

export function assistantPayload({ version, config, secret, clear_secret }) {
  return {
    version,
    config,
    clear_secret: !!clear_secret,
    ...(secret && !clear_secret ? { secret } : {}),
  }
}

export async function fetchAssistant() {
  return (await api.get(base)).data
}

export async function saveAssistant(form) {
  return (await api.put(base, assistantPayload(form), validationTimeout(form.config))).data
}

export async function tryAssistant(form, feature, sample) {
  const request = assistantPayload(form)
  if (feature) {
    request.feature = feature
    request.sample = sample
    if (feature === 'translation') request.language = form.config.translation.languages[0]
  }
  return (await api.post(base + '/test', request, validationTimeout(form.config))).data
}

export async function listTranslations(item, search) {
  return (
    await api.get(jobs, { params: { item_guid: item || undefined, query: search || undefined } })
  ).data
}

export function assistantError(code, t, te) {
  const key = typeof code === 'string' && /^[a-z_]+$/.test(code) ? 'assistant.error.' + code : ''
  return key && te(key) ? t(key) : t('assistant.error.invalid')
}

export async function manageTranslation(job) {
  if (['queued', 'running'].includes(job.state)) {
    await api.post(jobs + '/' + job.guid + '/cancel')
  } else {
    await api.post(jobs + '/' + job.item_guid + '/regenerate/' + encodeURIComponent(job.language))
  }
}
