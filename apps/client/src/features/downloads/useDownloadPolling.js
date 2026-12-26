import { ref, onScopeDispose } from 'vue'
import { useInterval } from 'src/shared/composables/useInterval'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { getMediaAvailability } from 'src/features/library/mediaService'
import { logger } from 'src/shared/utils/logger'
import { readDownloadPhase, readDownloadProgress } from 'src/features/downloads/downloadPhase'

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
export function useDownloadPolling({
  uuid,
  status,
  loading,
  onAvailable,
  gamePlatform,
  onUnavailable,
}) {
  const wsStore = useWebSocket()
  const downloadProgress = ref(0)
  const downloadPhase = ref('')

  let active = null
  const poller = useInterval(() => active?.poll(), 5000)

  // Both play and availability responses carry the server's normalized phase.
  // Older servers only supply a status. Never infer a retry from a progress drop.
  function setDownloadState(response) {
    const phase = readDownloadPhase(response)
    if (phase) downloadPhase.value = phase
    const progress = readDownloadProgress(response.download_progress)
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
    const platform = gamePlatform?.()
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
        // An import of another version of this game is not our target.
        return platform ? poll() : resumePlayback()
      }
    }

    async function poll() {
      if (pending || !current()) return
      pending = true
      try {
        const availability = platform
          ? await getMediaAvailability(guid, platform)
          : await getMediaAvailability(guid)
        if (!current()) return
        if (availability.status === 'available') return resumePlayback()
        if (
          platform &&
          onUnavailable &&
          !['downloading', 'searching'].includes(availability.status)
        ) {
          stop()
          return onUnavailable(availability)
        }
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

  // The socket subscription must end with the polling scope too.
  onScopeDispose(stop)

  return {
    downloadProgress,
    downloadPhase,
    setDownloadState,
    start,
    stop,
    reset,
  }
}
