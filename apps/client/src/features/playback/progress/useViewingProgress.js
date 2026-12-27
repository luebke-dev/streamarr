import { ref } from 'vue'
import { videoSample } from './playbackSample'
import { realPlayerTime } from 'src/features/playback/progress/playbackPosition'
import { api } from 'src/shared/api/client'
import { getPlaybackResume } from 'src/features/playback/progress/historyApi'
import { offlineItem, rememberVideoProgress } from 'src/features/downloads/offlineLibrary'
import { useInterval } from 'src/shared/composables/useInterval'
import { getAccessToken, getServerUrl } from 'src/platform/authStorage'

/**
 * Manages viewing-history progress for a media item:
 *   - loads the resume position from the backend (or party state)
 *   - posts periodic progress updates while the player is running
 *   - persists final progress on page unload (via fetch + keepalive)
 *
 * The composable owns the 30s polling interval; the consumer is responsible
 * for calling startProgressUpdates() once the player is ready and
 * stopProgressUpdates() on teardown / state reset.
 *
 * Args (all reactive refs unless noted):
 *   - uuid             current media item id
 *   - contentType      'movie' | 'episode' | ...
 *   - authStore        pinia auth store (read-only, for `.user`)
 *   - partySync        party sync helper (for applyResumePosition)
 *   - videoJsPlayer    ref<videojs.Player|null>
 *   - videoDuration    fallback duration when player.duration() is missing
 *   - duration         current player duration (used by saveProgressOnUnload)
 *   - sessionId, playToken  passed through unchanged for the unload handler
 *   - transcodeStartPosition  offset of the current transcode (stream time → real time)
 *
 * Returns: { lastPosition, loadViewingHistory, updateProgress,
 *            saveProgressOnUnload, startProgressUpdates, stopProgressUpdates }
 */
export function useViewingProgress({
  uuid,
  downloadKey,
  contentType,
  playlistId,
  playlistIndex,
  authStore,
  partySync,
  videoJsPlayer,
  streamInfo,
  playbackMethod,
  contentInfo,
  videoDuration,
  duration,
  sessionId,
  playToken,
  transcodeStartPosition,
}) {
  const lastPosition = ref(0)
  let downloadReport = 0

  function realPosition() {
    return realPlayerTime(videoJsPlayer.value, transcodeStartPosition, videoDuration.value)
  }

  function progressExtraData() {
    if (!playlistId?.value) return null
    return {
      playlist_guid: playlistId.value,
      playlist_index: playlistIndex?.value ?? 0,
    }
  }

  function playbackPayload(
    currentTime,
    videoDur,
    { isPaused = false, downloadKey: key = downloadKey?.value } = {},
  ) {
    const durationSeconds = videoDur > 0 && isFinite(videoDur) ? Math.floor(videoDur) : null
    return {
      position_seconds: Math.max(0, Math.floor(currentTime || 0)),
      telemetry: videoSample(
        streamInfo?.value,
        key ? 'offline' : playbackMethod?.value,
        videoJsPlayer.value,
      ),
      duration_seconds: durationSeconds,
      client_session_id: sessionId.value || playToken.value || null,
      device_id: authStore.deviceId || null,
      is_paused: isPaused,
      media_type: contentType.value,
      media_title: contentInfo?.value?.title || contentInfo?.value?.name || null,
      playlist_guid: playlistId?.value || null,
      playlist_index: playlistIndex?.value ?? null,
      extra_data: progressExtraData(),
    }
  }

  async function reportPlaystate(eventName, currentTime = 0, videoDur = null, options = {}) {
    const mediaGuid = options.uuid || uuid.value
    const key = options.downloadKey === undefined ? downloadKey?.value : options.downloadKey
    if (!mediaGuid || (key && offlineItem(mediaGuid)?.key !== key)) return false
    const revision = key ? ++downloadReport : null
    const remember = (pending = false) => {
      if (revision !== downloadReport) return false
      try {
        return rememberVideoProgress(mediaGuid, key, currentTime, videoDur, pending)
      } catch {
        return false
      }
    }
    if (key && (!navigator.onLine || authStore.serverUnavailable || !authStore.user))
      return remember(true)
    if (!authStore.user) return false
    const endpoint =
      eventName === 'start'
        ? 'playing'
        : eventName === 'stop' || eventName === 'finish'
          ? 'stopped'
          : 'progress'
    try {
      await api.post(`/api/viewing-history/${mediaGuid}/${endpoint}`, {
        ...playbackPayload(currentTime, videoDur, options),
        ...(['resume', 'seek'].includes(eventName) && { event_name: eventName }),
      })
      if (key) remember()
      return true
    } catch (error) {
      if (key && (!error.response || error.response.status >= 500)) return remember(true)
      return false
    }
  }

  async function loadViewingHistory() {
    // If in a party, use the party's current playback position
    if (partySync.applyResumePosition(lastPosition)) {
      return
    }

    try {
      const guid = uuid.value
      const history = await getPlaybackResume(guid, contentType.value)
      if (uuid.value === guid) lastPosition.value = history?.progress_seconds ?? 0
    } catch {
      // Silently fail if no history
    }
  }

  async function updateProgress(currentTime, videoDur, options = {}) {
    if (!videoDur) return false
    return reportPlaystate(options.eventName || 'progress', currentTime, videoDur, {
      isPaused: Boolean(options.isPaused),
      uuid: options.uuid,
      downloadKey: options.downloadKey,
    })
  }

  function saveProgressOnUnload() {
    const token = getAccessToken()
    const baseUrl = getServerUrl(window.location.origin).replace(/\/+$/, '')

    // Save viewing progress
    if (videoJsPlayer.value && duration.value > 0) {
      const currentTime = realPosition()
      const progressData = playbackPayload(currentTime, videoDuration.value || duration.value)
      // Use fetch with keepalive for unload - supports headers unlike sendBeacon
      fetch(`${baseUrl}/api/viewing-history/${uuid.value}/stopped`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: token ? `Bearer ${token}` : '',
        },
        body: JSON.stringify(progressData),
        keepalive: true,
      }).catch(() => {
        // Ignore errors during unload
      })
    }

    // Stop streaming session and cleanup (temp files + library file)
    if (sessionId.value && playToken.value) {
      fetch(`${baseUrl}/api/stream/${sessionId.value}?delete_library_file=true`, {
        method: 'DELETE',
        headers: {
          Authorization: `Bearer ${playToken.value}`,
        },
        keepalive: true,
      }).catch(() => {
        // Ignore errors during unload
      })
    }
  }

  const poller = useInterval(() => {
    if (
      videoJsPlayer.value &&
      typeof videoJsPlayer.value.paused === 'function' &&
      !videoJsPlayer.value.paused()
    ) {
      const currentTime = realPosition()
      let playerDuration = videoDuration.value

      if (!playerDuration || !isFinite(playerDuration) || playerDuration === 0) {
        playerDuration = videoJsPlayer.value.duration()
      }

      if (playerDuration > 0) {
        updateProgress(currentTime, playerDuration)
      }
    }
  }, 30000)

  return {
    lastPosition,
    loadViewingHistory,
    updateProgress,
    reportPlaybackStarted: (currentTime = 0, videoDur = null) =>
      reportPlaystate('start', currentTime, videoDur),
    reportPlaybackStopped: (currentTime = 0, videoDur = null) =>
      reportPlaystate('stop', currentTime, videoDur),
    saveProgressOnUnload,
    startProgressUpdates: poller.start,
    stopProgressUpdates: poller.stop,
  }
}
