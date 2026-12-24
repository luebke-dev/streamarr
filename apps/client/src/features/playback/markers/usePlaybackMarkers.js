import { watch } from 'vue'
import { playerMarkers } from 'src/features/playback/markers/markerApi'

export function usePlaybackMarkers({
  markers,
  playingDownload,
  status,
  uuid,
  contentType,
  localOnly,
  unavailable,
}) {
  watch(
    uuid,
    () => {
      markers.value = null
    },
    { flush: 'sync' },
  )
  // Analysis runs in the worker after playback starts. Keep the current episode's
  // skip controls and timeline in sync without blocking the first frame.
  watch(
    [playingDownload, status, uuid, contentType, unavailable, localOnly],
    ([download, state, id, type, offline, local], _, cleanup) => {
      if (!['native-streaming', 'streamable'].includes(state) || !id || local || offline) return
      const episode = type === 'episode'
      if (!episode && !download) return
      const controller = new AbortController()
      let timer
      cleanup(() => {
        clearTimeout(timer)
        controller.abort()
      })
      let attempts = 0
      const complete = () =>
        Array.isArray(markers.value) &&
        ['intro', 'outro'].every((type) =>
          markers.value.some((marker) => marker.marker_type === type),
        )
      const refresh = async () => {
        if (controller.signal.aborted || complete() || unavailable()) return
        try {
          const data = await playerMarkers(id, controller.signal, download && episode && !attempts)
          if (controller.signal.aborted || uuid.value !== id) return
          markers.value = data
        } catch (error) {
          if (controller.signal.aborted || [401, 403, 404].includes(error.response?.status)) return
        }
        if (episode && !complete() && ++attempts < 16)
          timer = setTimeout(refresh, attempts < 5 ? 8000 : 25000)
      }
      timer = setTimeout(refresh, download ? 0 : 6000)
    },
    { immediate: true },
  )
}
