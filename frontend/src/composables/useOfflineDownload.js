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

import { useOfflineStore } from 'src/stores/offline'
import {
  canDownloadNatively,
  localPlaybackUrl,
  onNativeDownloadEvent,
  removeNativeDownload,
  startNativeDownload,
} from 'src/services/nativeOffline'

/** How long to wait for the server to produce a download URL for a queued item. */
const READY_ATTEMPTS = 20
const READY_DELAY_MS = 3000

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/**
 * @param {import('vue').Ref<string>|string} mediaGuidRef
 * @param {object} [options] test seams: attempt count and delay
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
  if (canDownload) {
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
        if (!id) return
        const local = await localPlaybackUrl(id).catch(() => null)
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
    busy.value = true
    error.value = ''
    progress.value = 0
    status.value = 'queued'

    try {
      await store.requestOfflineSync([guid()])
      if (request !== revision) return
      await report({ status: 'queued', progress: 0 })

      const item = await waitForDownloadUrl(request)
      if (request !== revision) return
      if (!item) {
        status.value = 'failed'
        error.value = 'Der Server hat keine Download-URL geliefert.'
        await report({ status: 'failed' })
        return
      }

      // Events first: the plugin can report progress before `download()` resolves.
      unsubscribe?.()
      unsubscribe = onNativeDownloadEvent((eventName, payload) => {
        if (payload?.mediaGuid !== guid()) return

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
      await startNativeDownload({ mediaGuid: guid(), url: item.download_url })
    } catch (failure) {
      if (request !== revision) return
      status.value = 'failed'
      error.value = failure?.message || 'Download konnte nicht gestartet werden.'
      await report({ status: 'failed' })
    } finally {
      if (request === revision) busy.value = false
    }
  }

  async function remove() {
    if (busy.value) return
    const request = revision
    busy.value = true
    try {
      await removeNativeDownload(guid())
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
    status,
    progress,
    error,
    busy,
    start,
    remove,
  }
}
