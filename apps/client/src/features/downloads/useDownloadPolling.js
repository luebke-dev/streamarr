import { ref, onScopeDispose } from 'vue'
import { useInterval } from 'src/shared/composables/useInterval'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { getMediaAvailability } from 'src/features/library/mediaService'
import { logger } from 'src/shared/utils/logger'
import {
  afterSearch,
  readDownloadPhase,
  readDownloadProgress,
} from 'src/features/downloads/downloadPhase'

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
  const downloadSpeed = ref(null)

  let active = null
  let submittedLookup = null
  let generation = 0
  const poller = useInterval(() => active?.poll(), 5000)

  // Both play and availability responses carry the server's normalized phase.
  // Older servers only supply a status. Never infer a retry from a progress drop.
  function setDownloadState(response) {
    const phase = readDownloadPhase(response)
    if (phase) downloadPhase.value = phase
    const progress = readDownloadProgress(response.download_progress)
    const speed = Number(response.download_speed_bps)
    downloadSpeed.value = Number.isFinite(speed) && speed > 0 ? speed : null
    if (phase === 'probing') downloadProgress.value = 0
    else if (phase === 'importing' || phase === 'completed') downloadProgress.value = 100
    else downloadProgress.value = progress
  }

  function reset() {
    submittedLookup = null
    downloadProgress.value = 0
    downloadPhase.value = ''
    downloadSpeed.value = null
  }

  function start() {
    stop()
    if (!uuid.value) return
    const guid = String(uuid.value)
    const platform = gamePlatform?.()
    const awaitingRelease = !platform && downloadPhase.value === 'searching'
    let failures = 0
    const current = () => active === session && String(uuid.value) === guid
    let pending = false

    async function resumePlayback() {
      if (!current()) return
      stop()
      const attempt = generation
      status.value = ''
      loading.value = true
      try {
        await onAvailable()
      } catch (error) {
        if (attempt !== generation || String(uuid.value) !== guid) return
        logger.error('Failed to resume playback after download', error)
        return unavailable({ status: 'error' })
      }
    }

    function handleEvent(event, data) {
      if (event === 'media_available' && String(data?.media_item_id) === guid) {
        // An import of another version of this game is not our target.
        return platform ? poll() : resumePlayback()
      }
    }

    function unavailable(state) {
      stop()
      loading.value = false
      if (onUnavailable) return onUnavailable(state)
      status.value = 'no-release'
    }

    async function poll() {
      if (pending || !current()) return
      pending = true
      try {
        const availability = platform
          ? await getMediaAvailability(guid, platform)
          : await getMediaAvailability(guid)
        if (!current()) return
        failures = 0
        if (availability.status === 'available') return resumePlayback()
        if (afterSearch(availability, awaitingRelease)) {
          // A single user start may claim the results once, even if /play
          // responds with another search before the job appears.
          if (submittedLookup === guid) return unavailable(availability)
          submittedLookup = guid
          return resumePlayback()
        }
        if (!['downloading', 'searching'].includes(availability.status)) {
          return unavailable(availability)
        }
        setDownloadState(availability)
      } catch (error) {
        if (!current()) return
        logger.debug('Download poll error', error)
        const code = error.response?.status
        if ([401, 403, 404].includes(code) || ++failures >= 3) {
          return unavailable({ status: 'error' })
        }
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
    generation++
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
    downloadSpeed,
    setDownloadState,
    start,
    stop,
    reset,
  }
}
