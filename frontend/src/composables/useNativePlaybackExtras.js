import { computed, watch } from 'vue'
import { playbackExtras } from 'src/composables/nativePlaybackExtras'
import { getServerUrl } from 'src/utils/authStorage'
import { getNativePlayer } from 'src/services/nativePlayer'
import { logger } from 'src/utils/logger'

export function useNativePlaybackExtras({
  trickplayManifest,
  previewSession,
  cancelAdvance,
  hasNextPlaybackItem,
  contentType,
  uuid,
  nextPlaybackItemData,
  qualityChoices,
  selectedQuality,
  sessionId,
  nativePlayer,
  nativeSurfaceRequested,
}) {
  const desktopSprites = computed(() => {
    const manifest = trickplayManifest.value
    const session = previewSession.value
    if (!session || manifest?.session_id !== session || !manifest.ready) return null
    const server = getServerUrl(window.location.origin).replace(/\/+$/, '')
    return {
      ...manifest,
      viaShell: true,
      sprites: manifest.sprites.map(({ url }) => ({
        url: url?.startsWith('/api/stream/' + session + '/trickplay/') ? server + url : '',
      })),
    }
  })
  const desktopNext = computed(() => {
    if (cancelAdvance.value || !hasNextPlaybackItem.value || contentType.value !== 'episode')
      return null
    return playbackExtras(uuid.value, null, null, [], 0, nextPlaybackItemData.value)
  })

  watch(
    [
      trickplayManifest,
      qualityChoices,
      selectedQuality,
      nextPlaybackItemData,
      sessionId,
      () => nativePlayer.state.value.loaded,
      cancelAdvance,
    ],
    () => {
      const state = nativePlayer.state.value
      if (!nativeSurfaceRequested.value || !state.loaded || state.itemGuid !== uuid.value) return
      const next =
        contentType.value === 'episode' && !cancelAdvance.value ? nextPlaybackItemData.value : null
      const extras = playbackExtras(
        uuid.value,
        sessionId.value,
        trickplayManifest.value,
        qualityChoices.value,
        selectedQuality.value,
        next,
      )
      getNativePlayer()
        ?.playbackExtras?.(extras)
        .catch((e) => logger.debug('Player extras unavailable', e))
    },
  )

  return { desktopSprites, desktopNext }
}
