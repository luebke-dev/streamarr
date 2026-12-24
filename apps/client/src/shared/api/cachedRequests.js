import { api } from 'src/shared/api/client'
import { useAuthStore } from 'src/shared/session/auth'
import { getConfiguredServerUrl } from 'src/platform/authStorage'
import { logger } from 'src/shared/utils/logger'
import { fetchCachedResponse } from 'src/shared/api/responseCache'

function stableStringify(value) {
  if (value == null || typeof value !== 'object') return JSON.stringify(value)
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`
  return `{${Object.keys(value)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${stableStringify(value[key])}`)
    .join(',')}}`
}

export function catalogScope(user) {
  if (!user?.guid) return null
  return JSON.stringify([getConfiguredServerUrl() || 'same-origin', user.guid, user.ui_language])
}

function currentUser() {
  try {
    return useAuthStore().user
  } catch (error) {
    logger.debug('API cache user scope unavailable', error)
    return null
  }
}

function cachedApiRequest(method, url, body, config, options) {
  const send = () => (method === 'GET' ? api.get(url, config) : api.post(url, body, config))
  const user = currentUser()
  // Never reuse an anonymous response across sign-ins or persist a bearer token.
  if (!user?.guid) return send()
  const catalog = catalogScope(user)
  const key = [
    method,
    getConfiguredServerUrl() || 'same-origin',
    JSON.stringify([user.guid, user.ui_language]),
    url,
    stableStringify({ params: config.params || {}, body }),
  ].join('|')
  return fetchCachedResponse({
    key,
    send,
    catalog,
    options,
    current: () => catalog === catalogScope(currentUser()),
  })
}

export function cachedApiGet(url, config, options) {
  return cachedApiRequest('GET', url, null, config || {}, options || {})
}

export function cachedApiPost(url, data, config, options) {
  return cachedApiRequest('POST', url, data || {}, config || {}, options || {})
}
