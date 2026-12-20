import { ref, onBeforeUnmount } from 'vue'
import { useInterval } from 'src/composables/useInterval'
import { useWebSocket } from 'src/composables/useWebSocket'
import { getMediaAvailability } from 'src/services/mediaService'
import { logger } from 'src/utils/logger'

/**
 * Polls the backend for download progress while a media item is still being
 * downloaded, and (preferred) listens for the WebSocket `media_available` event
 * to resume playback as soon as the file is on disk.
 *
 * The composable owns the polling lifecycle (interval + ws subscription) and
 * exposes:
 *   - downloadProgress (ref<number>) – 0..100
 *   - downloadPhase (ref<string>) – phase reported by the server
 *   - setDownloadState() – seed the state from an initial play response
 *   - start()  – begin polling and ws-subscribe (call after a download starts)
 *   - stop()   – cancel polling and unsubscribe
 *   - reset()  – clear progress/status state
 *
 * Args:
 *   - uuid (Ref<string>)            – the current media item id
 *   - status (Ref<string>)          – playback status string ('' to clear)
 *   - loading (Ref<boolean>)        – global loading flag
 *   - onAvailable (() => Promise)   – called when the file becomes available
 *                                     (typically: startPlayback)
 */
export function useDownloadPolling({ uuid, status, loading, onAvailable }) {
  const wsStore = useWebSocket()
  const downloadProgress = ref(0)
  const downloadPhase = ref('')

  let active = null
  const poller = useInterval(() => active?.poll(), 5000)

  function normalizeDownloadStatus(value) {
    return String(value || '')
      .trim()
      .toLowerCase()
      .replace(/[\s-]+/g, '_')
  }

  function normalizeProgress(value) {
    if (value == null) return null
    const progress = Number(value)
    if (!Number.isFinite(progress)) return null
    return Math.min(100, Math.max(0, progress))
  }

  // Both play and availability responses carry the server's normalized phase.
  // Older servers only supply a status. Never infer a retry from a progress drop.
  function setDownloadState(response) {
    const phase = normalizeDownloadStatus(
      response.download_phase || response.download_status || response.status,
    )
    if (phase) downloadPhase.value = phase
    const progress = normalizeProgress(response.download_progress)
    if (phase === 'probing') downloadProgress.value = 0
    else if (phase === 'importing' || phase === 'completed') downloadProgress.value = 100
    else if (progress != null) downloadProgress.value = progress
  }

  function reset() {
    downloadProgress.value = 0
    downloadPhase.value = ''
  }

  function start() {
    stop()
    if (!uuid.value) return
    const guid = String(uuid.value)
    const current = () => active === session && String(uuid.value) === guid
    let pending = false

    async function resumePlayback() {
      if (!current()) return
      stop()
      status.value = ''
      loading.value = true
      try {
        await onAvailable()
      } catch (error) {
        logger.error('Failed to resume playback after download', error)
      }
    }

    function handleEvent(event, data) {
      if (event === 'media_available' && String(data?.media_item_id) === guid) {
        return resumePlayback()
      }
    }

    async function poll() {
      if (pending || !current()) return
      pending = true
      try {
        const availability = await getMediaAvailability(guid)
        if (!current()) return
        if (availability.status === 'available') return resumePlayback()
        setDownloadState(availability)
      } catch (error) {
        logger.debug('Download poll error', error)
      } finally {
        pending = false
      }
    }

    const session = { guid, handleEvent, poll }
    active = session
    wsStore.subscribe('media_item', guid, handleEvent)
    poller.start()
  }

  function stop() {
    poller.stop()
    if (!active) return
    const { guid, handleEvent } = active
    active = null
    wsStore.unsubscribe('media_item', guid, handleEvent)
  }

  // The poller timer is cleared by useInterval's own onBeforeUnmount, but the
  // WebSocket subscription lives here and would otherwise survive unmount and
  // fire resumePlayback() against a torn-down page. Own the cleanup ourselves.
  onBeforeUnmount(stop)

  return {
    downloadProgress,
    downloadPhase,
    setDownloadState,
    start,
    stop,
    reset,
  }
}
