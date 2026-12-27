import { watch } from 'vue'

// Both renderers publish the same session. Only the native renderer may supply
// a more recent item ID during a playlist transition.
export function usePlaybackStatus({
  wsStore,
  uuid,
  contentType,
  contentInfo,
  nativeState,
  nativeVolume,
}) {
  function publish({ mediaGuid = uuid.value, isPlaying, volume, position, duration }) {
    const mediaTitle = contentInfo.value?.title || contentInfo.value?.name || null
    const mediaType = contentType.value
    const last = wsStore.currentPlayback.value
    // Mounting, blocked autoplay and native buffering can all report a
    // paused zero before the first frame. Keep real pauses at zero.
    if (!isPlaying && !position && last?.mediaGuid !== mediaGuid) return
    if (
      last?.mediaGuid === mediaGuid &&
      last.mediaTitle === mediaTitle &&
      last.mediaType === mediaType &&
      last.isPlaying === isPlaying &&
      last.volume === volume &&
      Math.floor(last.position) === Math.floor(position) &&
      Math.floor(last.duration) === Math.floor(duration)
    )
      return
    wsStore.updatePlaybackStatus({
      mediaGuid,
      mediaTitle,
      mediaType,
      isPlaying,
      volume,
      position,
      duration,
    })
  }

  let nativeActive = false
  watch(
    [nativeState, nativeVolume],
    ([state, volume]) => {
      const wasActive = nativeActive
      // A decoder can stay open and send more ticks after EOF. Never turn
      // the finished item back into a paused session on those ticks.
      nativeActive = state.active && !state.ended
      if (!nativeActive) {
        if (wasActive) wsStore.clearPlaybackStatus()
        return
      }
      publish({
        mediaGuid: state.itemGuid || uuid.value,
        isPlaying: state.loaded && !state.paused,
        volume,
        position: state.position,
        duration: state.duration,
      })
    },
    { deep: true },
  )

  return { publish, clear: () => wsStore.clearPlaybackStatus() }
}
