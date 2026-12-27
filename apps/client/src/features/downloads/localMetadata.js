import { syncOfflinePositions } from 'src/features/playback/progress/historyApi'
import { api } from 'src/shared/api/client'
import { catalogEntry, saveCatalogPage } from 'src/shared/api/apiCacheStorage'
import { downloadRevision, offlineScope, pinOfflineArtwork } from './offlineLibrary'
import { startDeviceDownloads } from './deviceDownloads'

const REFRESH_MS = 15 * 60 * 1000

export async function syncLocalMetadata(scope, signal) {
  if (!scope || signal.aborted || typeof indexedDB === 'undefined') return
  const current = () => !signal.aborted
  const path = '/api/media/local/metadata'
  const { data: versions } = await api.get(path + '/versions', { signal })
  if (!Array.isArray(versions) || versions.length !== 16)
    throw new Error('Invalid catalog versions')
  let changed = false
  for (const [bucket, version] of versions.entries()) {
    if (!current()) return
    const prefix = bucket.toString(16)
    if (version === (await catalogEntry(scope, prefix))) continue
    const items = []
    let after = null
    do {
      if (!current()) return
      const { data } = await api.get(path, { params: { bucket, after }, signal })
      if (!current()) return
      if (
        !Array.isArray(data?.items) ||
        data.items.some((row) => !row.guid.startsWith(prefix)) ||
        (data.next_cursor &&
          (data.next_cursor !== data.items.at(-1)?.guid || (after && data.next_cursor <= after)))
      ) {
        throw new Error('Invalid local media page')
      }
      items.push(...data.items)
      after = data.next_cursor
    } while (after)
    await saveCatalogPage(scope, prefix, items, version, current)
    changed = true
  }
  if (!current()) return
  const owner = offlineScope()
  if (owner) {
    if (changed || localStorage.getItem(owner + ':catalog') !== scope) {
      localStorage.setItem(owner + ':catalog', scope)
      downloadRevision.value++
    }
    await pinOfflineArtwork(signal)
  }
}

export function startMetadataSync(scope) {
  if (!scope) return
  const stopDownloads = startDeviceDownloads()
  const controller = new AbortController()
  let busy = false
  async function run() {
    if (busy || document.hidden || !navigator.onLine || controller.signal.aborted) return
    busy = true
    try {
      await Promise.allSettled([
        syncOfflinePositions(controller.signal),
        syncLocalMetadata(scope, controller.signal),
      ])
    } catch {
      // Old servers, interrupted transfers and storage limits must not block playback.
    } finally {
      busy = false
    }
  }
  const timer = setTimeout(run, 2500)
  const interval = setInterval(run, REFRESH_MS)
  document.addEventListener('visibilitychange', run)
  window.addEventListener('online', run)
  return () => {
    stopDownloads?.()
    controller.abort()
    clearTimeout(timer)
    clearInterval(interval)
    window.removeEventListener('online', run)
    document.removeEventListener('visibilitychange', run)
  }
}
