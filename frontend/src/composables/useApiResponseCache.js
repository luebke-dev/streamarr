import { api } from 'boot/axios'
import { useAuthStore } from 'src/stores/auth'
import { getConfiguredServerUrl } from 'src/utils/authStorage'
import { logger } from 'src/utils/logger'
import {
  catalogEntry,
  invalidatePersistentEntries,
  readPersistentEntry,
  writePersistentEntry,
} from 'src/utils/apiCacheStorage'

const MEMORY_CACHE_MAX_ENTRIES = 200
const memoryCache = new Map()
const pendingRequests = new Map()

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

function userScope() {
  try {
    const user = useAuthStore().user
    if (user?.guid) return JSON.stringify([user.guid, user.ui_language])
  } catch (error) {
    logger.debug('API cache user scope unavailable', error)
  }
  return null
}

function remember(key, entry) {
  memoryCache.delete(key)
  memoryCache.set(key, entry)
  while (memoryCache.size > MEMORY_CACHE_MAX_ENTRIES) {
    memoryCache.delete(memoryCache.keys().next().value)
  }
}

async function cachedApiRequest(
  method,
  url,
  dataOrConfig = {},
  configOrOptions = {},
  maybeOptions = {},
) {
  const isGet = method.toLowerCase() === 'get'
  const config = isGet ? dataOrConfig || {} : configOrOptions || {}
  const body = isGet ? null : dataOrConfig || {}
  const options = isGet ? configOrOptions || {} : maybeOptions || {}
  // The static guest has its own short-lived state, isolated from storage.
  if (process.env.STREAMARR_DEMO) {
    return isGet ? api.get(url, config) : api.post(url, body, config)
  }
  const server = getConfiguredServerUrl() || 'same-origin'
  const scope = userScope()
  const send = () => (isGet ? api.get(url, config) : api.post(url, body, config))
  // Never reuse an anonymous response across sign-ins or persist a bearer token.
  if (!scope) return send()
  const key = [
    method.toUpperCase(),
    server,
    scope,
    url,
    stableStringify({ params: config.params || {}, body }),
  ].join('|')
  const persist = options.persist !== false
  const ttlMs = options.ttlMs ?? 60_000
  const staleTtlMs = options.staleTtlMs ?? 10 * 60_000
  const current = () =>
    scope === userScope() && server === (getConfiguredServerUrl() || 'same-origin')
  let cached = memoryCache.get(key)
  if (!cached && persist) {
    const generation = invalidation
    const saved = await readPersistentEntry(key)
    if (!current()) throw new Error('API cache scope changed')
    cached = memoryCache.get(key) || (generation === invalidation && saved)
    if (cached?.staleAt > Date.now()) remember(key, cached)
  }
  const now = Date.now()
  // One-shot, memory-only handover from prefetch to the next player.
  // Never reuse a persistent preview as a playback response.
  if (options.playback && cached?.prepared) {
    const { prepared } = cached
    if (!options.preparePlayback || prepared.until <= now) delete cached.prepared
    if (prepared.until > now) return { data: prepared.data, cached: true, stale: false }
  }
  if (cached?.expiresAt > now && !options.preview && !options.revalidate) {
    return { data: cached.data, cached: true, stale: false }
  }

  const stale = cached?.staleAt > now
  if (stale && options.preview) options.onPreview?.(cached.data)
  if (!stale && options.onPreview && options.previewGuid) {
    const generation = invalidation
    const item = await catalogEntry(catalogScope(useAuthStore().user), options.previewGuid)
    if (!current()) throw new Error('API cache scope changed')
    if (generation === invalidation && item) options.onPreview(options.preview(item))
  }
  let pending = pendingRequests.get(key)
  if (!pending) {
    pending = { invalidated: false }
    pending.request = send()
      .then((response) => {
        // A late response after logout or a metadata edit must not recreate the old record.
        if (pendingRequests.get(key) === pending && current()) {
          const time = Date.now()
          const data = options.preview ? options.preview(response.data) : response.data
          const entry = { data, expiresAt: time + ttlMs, staleAt: time + staleTtlMs }
          const prepared =
            options.preparePlayback && response.data?.files?.length
              ? { data: response.data, until: time + 40000 }
              : null
          remember(key, prepared ? { ...entry, prepared } : entry)
          if (persist) void writePersistentEntry(key, entry)
        }
        return response
      })
      .finally(() => {
        if (pendingRequests.get(key) === pending) pendingRequests.delete(key)
      })
    pendingRequests.set(key, pending)
  }
  const { request } = pending
  const refresh = (response) => {
    if (!pending.invalidated && current()) options.onRefresh?.(response.data)
  }
  // For detailed playback requests only a safe display preview is stored.
  // Never use it to answer file, release or availability queries.
  if (stale && !options.preview) {
    request
      .then(refresh)
      .catch((error) => logger.debug('API cache background refresh failed', error))
    return { data: cached.data, cached: true, stale: true }
  }
  const response = await request
  refresh(response)
  return response
}

export function cachedApiGet(url, config = {}, options = {}) {
  return cachedApiRequest('get', url, config, options)
}

export function cachedApiPost(url, data = {}, config = {}, options = {}) {
  return cachedApiRequest('post', url, data, config, options)
}

function keyMatchesResource(key, match) {
  if (key.includes(match)) return true
  const url = key.split('|')[3] || ''
  return Boolean(url) && match.startsWith(`${url}/`)
}

let invalidation = 0

export function invalidateApiCache(match) {
  invalidation++
  const matches = Array.isArray(match) ? match : [match]
  const predicate = (key) =>
    !match ||
    matches.some((rule) => (typeof rule === 'function' ? rule(key) : keyMatchesResource(key, rule)))
  for (const key of memoryCache.keys()) if (predicate(key)) memoryCache.delete(key)
  for (const [key, pending] of pendingRequests) {
    if (!predicate(key)) continue
    pending.invalidated = true
    pendingRequests.delete(key)
  }
  return invalidatePersistentEntries(match ? predicate : null)
}
