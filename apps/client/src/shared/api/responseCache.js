import { logger } from 'src/shared/utils/logger'
import {
  catalogEntry,
  readPersistentEntry,
  writePersistentEntry,
  invalidatePersistentEntries,
} from 'src/shared/api/apiCacheStorage'

// Logout and edits must invalidate the same in-flight requests, without
// depending on the current user or initializing the authentication store.
const MEMORY_CACHE_MAX_ENTRIES = 200
const memoryCache = new Map()
const pendingRequests = new Map()

function remember(key, entry) {
  memoryCache.delete(key)
  memoryCache.set(key, entry)
  while (memoryCache.size > MEMORY_CACHE_MAX_ENTRIES) {
    memoryCache.delete(memoryCache.keys().next().value)
  }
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

export async function fetchCachedResponse({ key, send, current, catalog, options }) {
  const persist = options.persist !== false
  const ttlMs = options.ttlMs ?? 60_000
  const staleTtlMs = options.staleTtlMs ?? 10 * 60_000
  let cached = memoryCache.get(key)
  if (!cached && persist && !pendingRequests.has(key)) {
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
  if (!stale && options.preview && options.onPreview && options.previewGuid) {
    const generation = invalidation
    const item = await catalogEntry(catalog, options.previewGuid)
    if (!current()) throw new Error('API cache scope changed')
    if (generation === invalidation && item) options.onPreview(options.preview(item))
  }
  let pending = pendingRequests.get(key)
  if (!pending) {
    pending = { invalidated: false }
    // Only opt-in, complete responses can be reused after a 304. A preview
    // cannot satisfy a detailed playback or availability request.
    const conditional = options.conditional && !options.preview
    const validator = conditional && stale ? cached.etag : undefined
    pending.request = send(validator)
      .then((response) => {
        const etag = conditional ? response.headers?.etag : undefined
        // A browser cache can also translate a 304 into a 200 with the same tag.
        if (validator && (response.status === 304 || validator === etag)) {
          if (pendingRequests.get(key) === pending && current()) {
            const time = Date.now()
            remember(key, { ...cached, expiresAt: time + ttlMs, staleAt: time + staleTtlMs })
          }
          return { ...response, data: cached.data }
        }
        // A late response after logout or a metadata edit must not recreate the old record.
        if (pendingRequests.get(key) === pending && current()) {
          const time = Date.now()
          const data = options.preview ? options.preview(response.data) : response.data
          const entry = { data, expiresAt: time + ttlMs, staleAt: time + staleTtlMs }
          if (etag) entry.etag = etag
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
    if (stale && options.conditional && response.data === cached.data) return
    if (!pending.invalidated && current()) options.onRefresh?.(response.data)
  }
  // For detailed playback requests only a safe display preview is stored.
  // Never use it to answer file, release or availability queries.
  if (stale && !options.preview && !options.waitForRefresh) {
    request
      .then(refresh)
      .catch((error) => logger.debug('API cache background refresh failed', error))
    return { data: cached.data, cached: true, stale: true }
  }
  const response = await request
  refresh(response)
  return response
}
