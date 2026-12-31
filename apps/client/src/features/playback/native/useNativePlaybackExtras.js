import { computed } from 'vue'
import { upcomingEpisode, previewManifest } from 'src/features/playback/native/nativePlaybackExtras'
import { getServerUrl } from 'src/platform/authStorage'
import { isDesktopApp } from 'src/platform/runtime'

export function useNativePlaybackExtras({
  trickplayManifest,
  previewSession,
  cancelAdvance,
  nextEpisode,
  contentType,
}) {
  const nativeSprites = computed(() => {
    const manifest = trickplayManifest.value
    const session = previewSession.value
    const server = getServerUrl(window.location.origin).replace(/\/+$/, '')
    const preview = previewManifest(manifest, session, server)
    if (!preview) return null
    return {
      ...manifest,
      viaShell: isDesktopApp(),
      sprites: preview.urls.map((url) => ({ url })),
    }
  })
  const nextUp = computed(() => {
    if (cancelAdvance.value || contentType.value !== 'episode' || !nextEpisode.value) return null
    return upcomingEpisode(nextEpisode.value)
  })
  return { nativeSprites, nextUp }
}
