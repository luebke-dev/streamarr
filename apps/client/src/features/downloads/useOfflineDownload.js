/**
 * Bringing one media item onto the device.
 *
 * The three participants are deliberately kept apart: the server owns the state machine
 * (`/devices/{guid}/offline-items`), the plugin owns the bytes, and this composable owns only
 * the order in which they are told about each other. Anything else — a local copy of "what
 * should be downloaded" — would be a fourth opinion about the same fact.
 *
 * The visible states are the server's: `queued` until the manifest offers a download URL,
 * `downloading` while bytes arrive, `ready` when the file is closed and renamed.
 */

import { ref, watch, onScopeDispose } from 'vue'

import {
  offlineScope,
  offlineItem,
  rememberDownload,
  forgetDownload,
  checkDownloads,
} from 'src/features/downloads/offlineLibrary'
import { useOfflineStore } from 'src/features/downloads/offline'
import {
  canDownloadNatively,
  canPrefetch,
  localPlaybackUrl,
  onNativeDownloadEvent,
  removeNativeDownload,
  startNativeDownload,
} from 'src/platform/nativeOffline'

/** How long to wait for the server to produce a download URL for a queued item. */
const READY_ATTEMPTS = 20
const READY_DELAY_MS = 3000

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/**
 * @param {import('vue').Ref<string>|string} mediaGuidRef
 * @param {object} [options] Current playback data and optional retry limits.
 */
export function useOfflineDownload(mediaGuidRef, options = {}) {
  const attempts = options.attempts ?? READY_ATTEMPTS
  const delayMs = options.delayMs ?? READY_DELAY_MS

  const store = useOfflineStore()

  const status = ref('idle')
  const progress = ref(0)
  const error = ref('')
  const busy = ref(false)

  const guid = () => (typeof mediaGuidRef === 'string' ? mediaGuidRef : mediaGuidRef.value)

  let unsubscribe = null
  let revision = 0
  const canDownload = canDownloadNatively()
  const allowed = ref(false)
  if (canDownload && !options.prepared) {
    watch(
      guid,
      async (id, _, invalidate) => {
        revision++
        busy.value = false
        let stale = false
        invalidate(() => {
          stale = true
        })
        unsubscribe?.()
        unsubscribe = null
        status.value = 'idle'
        progress.value = 0
        error.value = ''
        allowed.value = false
        if (!id) return
        const permitted = await checkDownloads().catch(() => false)
        if (stale || !permitted) return
        allowed.value = true
        const key = offlineItem(id)?.key
        if (!key) return
        const local = await localPlaybackUrl(key).catch(() => null)
        if (!stale && local && status.value === 'idle') {
          status.value = 'ready'
          progress.value = 100
        }
      },
      { immediate: true },
    )
  }

  async function report(fields) {
    try {
      await store.updateOfflineItem(guid(), fields)
    } catch {
      // Reporting is bookkeeping, not playback: a failed status update must not make a
      // finished download look broken. It is logged by the store, the file is on disk either way.
    }
  }

  /** Polls the manifest until the server hands out a download URL for this item. */
  async function waitForDownloadUrl(request) {
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      await store.fetchManifest({ force: true })
      if (request !== revision) return null
      const item = store.findManifestItem(guid(), { forDownload: true })
      if (item?.download_url) return item
      if (attempt < attempts - 1) await wait(delayMs)
    }
    return null
  }

  async function start() {
    if (busy.value) return
    const request = revision
    let queued = false
    busy.value = true
    error.value = ''
    progress.value = 0
    status.value = 'queued'

    try {
      const scope = offlineScope()
      const prepared = options.prepared
      if (
        !scope ||
        (prepared ? prepared.scope !== scope : !(await checkDownloads())) ||
        navigator.onLine === false
      ) {
        throw new Error('Offline-Downloads nicht verfügbar.')
      }
      if (request !== revision || scope !== offlineScope()) return
      if (options.wifiOnly) {
        const key = offlineItem(guid())?.key
        if (key && (await localPlaybackUrl(key))) {
          if (request === revision) status.value = 'ready'
          return
        }
        if (!(await canPrefetch())) {
          if (request === revision) status.value = 'idle'
          return
        }
        if (scope !== offlineScope() || request !== revision) return
      }
      // Album/playlist transfers already have an authorized entry from a
      // batched sync request. Use the same native events and progress reports.
      if (!prepared) {
        await store.requestOfflineSync([guid()])
        if (request !== revision || scope !== offlineScope()) return
        await report({ status: 'queued', progress: 0 })
      }
      queued = true
      const item = prepared ? prepared.entry : await waitForDownloadUrl(request)
      if (request !== revision) return
      if (!item) {
        status.value = 'failed'
        error.value = 'Der Server hat keine Download-URL geliefert.'
        await report({ status: 'failed' })
        return
      }

      if (scope !== offlineScope()) return
      const key = rememberDownload(
        guid(),
        item,
        options.wifiOnly,
        options.playbackData?.value,
        prepared?.track,
      )
      // Events first: the plugin can report progress before `download()` resolves.
      unsubscribe?.()
      unsubscribe = onNativeDownloadEvent((eventName, payload) => {
        if (payload?.mediaGuid !== key || scope !== offlineScope() || revision !== request) return

        if (eventName === 'download:progress') {
          status.value = 'downloading'
          progress.value =
            payload.total > 0 ? Math.round((payload.downloaded / payload.total) * 100) : 0
        }

        if (eventName === 'download:done') {
          status.value = 'ready'
          progress.value = 100
          report({
            status: 'ready',
            progress: 100,
            downloadedBytes: payload.bytes,
            totalBytes: payload.bytes,
          })
        }

        if (eventName === 'download:error') {
          status.value = 'failed'
          error.value = payload.message || 'Download fehlgeschlagen.'
          report({ status: 'failed' })
        }
      })

      status.value = 'downloading'
      await report({ status: 'downloading', progress: 0 })
      if (request !== revision) return
      if (scope !== offlineScope()) return
      await startNativeDownload({
        mediaGuid: key,
        url: item.download_url,
        ...(options.wifiOnly ? { wifiOnly: true, limitGB: options.limitGB } : {}),
      })
    } catch (failure) {
      if (request !== revision) return
      status.value = 'failed'
      error.value = failure?.message || 'Download konnte nicht gestartet werden.'
      if (queued) await report({ status: 'failed' })
    } finally {
      if (request === revision) busy.value = false
    }
  }

  async function remove() {
    if (busy.value) return
    const request = revision
    busy.value = true
    try {
      const item = offlineItem(guid())
      if (!item) return
      await removeNativeDownload(item.key)
      forgetDownload(item.guid)
      if (request !== revision) return
      await report({ status: 'removed' })
      if (request !== revision) return
      status.value = 'idle'
      progress.value = 0
    } catch (failure) {
      if (request !== revision) return
      error.value = failure?.message || 'Löschen fehlgeschlagen.'
    } finally {
      if (request === revision) busy.value = false
    }
  }

  onScopeDispose(() => {
    revision++
    // A listener that outlives its component keeps reporting progress for a page nobody is on.
    unsubscribe?.()
    unsubscribe = null
  })

  return {
    canDownload,
    allowed,
    status,
    progress,
    error,
    busy,
    start,
    remove,
  }
}
