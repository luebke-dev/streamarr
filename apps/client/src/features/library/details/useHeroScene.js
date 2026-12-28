import { computed, shallowRef, watch } from 'vue'
import { api } from 'src/shared/api/client'
import { useAuthStore } from 'src/shared/session/auth'
import { getConfiguredServerUrl } from 'src/platform/authStorage'
import { useGameFeed } from 'src/features/gaming/sessions/gameFeed'
import { isMediaGuid } from 'src/shared/utils/posterUrls'
import { scenePreviewPath } from 'src/features/remote-control/playbackScene'
import { useActivePlayback } from '../home/useActivePlayback'

// Only match the user's current players against this title. Reuse the device
// and PiP subscriptions from Continue. Do not fetch a show's entire episode list.
export function useHeroScene(mediaGuid, visible) {
  const auth = useAuthStore()
  const owner = () => visible.value && isMediaGuid(mediaGuid()) && auth.user?.guid
  const { sessions } = useGameFeed(() => (owner() ? 'sessions' : null))
  const { sources, sceneFor } = useActivePlayback(owner, sessions)
  const resolved = shallowRef(null)
  const videos = computed(() => {
    const ids = []
    for (const [guid, players] of sources.value) {
      if (
        isMediaGuid(guid) &&
        players.some((player) => /^(?:movie|episode|video)s?$/i.test(player.kind))
      )
        ids.push(guid)
    }
    return ids.slice(0, 64).sort().join(',')
  })
  // Position changes and device heartbeats do not trigger badge lookups.
  watch(
    [owner, getConfiguredServerUrl, mediaGuid, videos],
    async ([user, , guid, ids], _, cleanup) => {
      resolved.value = null
      if (!user || !ids) return
      const controller = new AbortController()
      cleanup(() => controller.abort())
      const candidates = ids.split(',')
      try {
        const { data } = await api.post('/api/overlays/badges', candidates, {
          params: { preview_for: guid },
          signal: controller.signal,
        })
        if (controller.signal.aborted) return
        const matches = candidates.filter((id) =>
          ['still', 'live'].includes(data[id]?.scene_preview?.hero),
        )
        // If two episodes of this show are playing, do not choose one arbitrarily.
        if (matches.length === 1)
          resolved.value = { id: matches[0], settings: data[matches[0]].scene_preview }
      } catch {
        // The title artwork remains available when the connection is interrupted.
      }
    },
    { immediate: true },
  )
  return computed(() => {
    const match = resolved.value
    if (!match) return null
    return scenePreviewPath(sceneFor(match.id), match.settings, 'hero')
  })
}
