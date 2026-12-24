import { computed, watch } from 'vue'
import { playbackExtras, previewManifest } from 'src/features/playback/native/nativePlaybackExtras'
import { getServerUrl } from 'src/platform/authStorage'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { logger } from 'src/shared/utils/logger'

export function useNativePlaybackExtras({
  trickplayManifest,
  previewSession,
  cancelAdvance,
  navigationControlState,
  contentType,
  uuid,
  qualityChoices,
  selectedQuality,
  sessionId,
  nativePlayer,
  nativeSurfaceRequested,
}) {
  const desktopSprites = computed(() => {
    const manifest = trickplayManifest.value
    const session = previewSession.value
    const server = getServerUrl(window.location.origin).replace(/\/+$/, '')
    const preview = previewManifest(manifest, session, server)
    if (!preview) return null
    return {
      ...manifest,
      viaShell: true,
      sprites: preview.urls.map((url) => ({ url })),
    }
  })
  const upcoming = computed(() => {
    const navigation = navigationControlState.value
    return !cancelAdvance.value && navigation.hasNextEpisode && contentType.value === 'episode'
      ? navigation.nextEpisodeData
      : null
  })
  const desktopNext = computed(() =>
    upcoming.value ? playbackExtras(uuid.value, null, null, [], 0, upcoming.value) : null,
  )

  watch(
    [
      trickplayManifest,
      qualityChoices,
      selectedQuality,
      navigationControlState,
      upcoming,
      uuid,
      sessionId,
      nativeSurfaceRequested,
      () => nativePlayer.state.value.loaded,
      () => nativePlayer.state.value.itemGuid,
    ],
    () => {
      const state = nativePlayer.state.value
      if (!nativeSurfaceRequested.value || !state.loaded || state.itemGuid !== uuid.value) return
      const { showEpisodeControls, hasPreviousEpisode, hasNextEpisode } =
        navigationControlState.value
      const extras = playbackExtras(
        uuid.value,
        sessionId.value,
        trickplayManifest.value,
        qualityChoices.value,
        selectedQuality.value,
        upcoming.value,
      )
      // The end-of-episode countdown can be cancelled independently of manual navigation.
      if (showEpisodeControls) {
        extras.navigation = { previous: hasPreviousEpisode, next: hasNextEpisode }
      }
      getNativePlayer()
        ?.playbackExtras?.(extras)
        .catch((e) => logger.debug('Player extras unavailable', e))
    },
    { immediate: true },
  )

  return { desktopSprites, desktopNext }
}
