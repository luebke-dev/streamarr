import { shallowRef, watch } from 'vue'
import { listNativeDownloads, onNativeDownloadEvent } from 'src/platform/nativeOffline'
import {
  checkDownloads,
  downloadHierarchy,
  downloadRevision,
  offlineItems,
  offlineScope,
  refreshDownloads,
} from './offlineLibrary'

// A reservation in the manifest is not a file. Both native clients exclude partial transfers.
export async function storedDownloads(store) {
  const owner = offlineScope()
  if (!owner) return []
  const files = new Map()
  for (const { mediaGuid, bytes } of await listNativeDownloads()) {
    if (mediaGuid && bytes > 0) files.set(mediaGuid, bytes)
  }
  if (owner !== offlineScope()) return []
  if (store && navigator.onLine) {
    try {
      await refreshDownloads(store, files)
    } catch (error) {
      if (error.response && error.response.status < 500) throw error
    }
  }
  if (owner !== offlineScope()) return []
  return offlineItems()
    .filter((item) => files.has(item.key))
    .map((item) => ({ ...item, bytes: files.get(item.key) }))
}

const library = shallowRef(null)

export function deviceCopy(guid, total) {
  const index = library.value
  if (!index) return null
  const saved = index.files.has(guid)
  const count = index.counts.get(guid)
  if ((!saved && !count) || index.owner !== offlineScope()) return null
  return saved || count === total ? 'complete' : 'partial'
}

async function parents(item, cache) {
  if (item.type === 'music' && item.albumGuid) return [item.albumGuid, item.artistGuid]
  if (item.type !== 'episode' && item.type !== 'music') return []
  const { media, parent } = await downloadHierarchy(item, cache)
  return [media?.parent_guid, parent?.parent_guid]
}

async function indexDownloads(items) {
  const counts = new Map()
  const cache = new Map()
  const files = new Set(items.map((item) => item.guid.toLowerCase()))
  await Promise.all(
    items.map(async (item) => {
      const ids = await parents(item, cache).catch(() => [])
      for (const id of new Set(ids)) {
        if (!id) continue
        const guid = id.toLowerCase()
        counts.set(guid, (counts.get(guid) || 0) + 1)
      }
    }),
  )
  return { files, counts }
}

// One inventory per signed-in native client. Posters only read the in-memory index.
export function startDeviceDownloads() {
  const owner = offlineScope()
  if (!owner) return
  let revision = 0
  let timer
  function refresh(checkAccess = false) {
    const request = ++revision
    clearTimeout(timer)
    if (document.hidden || owner !== offlineScope() || !offlineItems().length) {
      library.value = null
      return
    }
    const current = () => request === revision && owner === offlineScope()
    async function read() {
      if (checkAccess && !(await checkDownloads())) {
        if (current()) library.value = null
        return
      }
      if (!current()) return
      const items = await storedDownloads()
      if (!current()) return
      const index = await indexDownloads(items)
      if (!current()) return
      library.value = { owner, ...index }
      const expires = items.reduce(
        (soonest, item) => (item.expires ? Math.min(soonest, Date.parse(item.expires)) : soonest),
        Infinity,
      )
      if (Number.isFinite(expires))
        timer = setTimeout(refresh, Math.min(2147483647, expires - Date.now()))
    }
    void read().catch(() => {
      if (current()) library.value = null
    })
  }
  const visible = () => refresh(true)
  const stop = watch(downloadRevision, () => refresh())
  const unsubscribe = onNativeDownloadEvent(() => refresh(), ['download:done', 'download:error'])
  document.addEventListener('visibilitychange', visible)
  visible()
  return () => {
    revision++
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', visible)
    stop()
    void unsubscribe()
    library.value = null
  }
}
