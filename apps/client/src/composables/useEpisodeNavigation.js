import { computed, onScopeDispose, ref, watch } from 'vue'
import { api } from 'src/shared/api/client'
import { logger } from 'src/shared/utils/logger'

export async function episodeNeighbours(id, signal) {
  const base = `/api/media/${id}/`
  try {
    return (await api.get(base + 'episode-navigation', { signal })).data
  } catch (error) {
    // Clients can be upgraded before their self-hosted server.
    if (signal?.aborted || error.response?.status !== 404) throw error
    const responses = await Promise.all(
      ['previous-episode', 'next-episode'].map((route) => api.get(base + route, { signal })),
    )
    return Object.assign({}, ...responses.map(({ data }) => data))
  }
}

export function useEpisodeNavigation({ uuid, contentType, router }) {
  const previousEpisodeData = ref(null)
  const nextEpisodeData = ref(null)
  const hasPreviousEpisode = computed(() => !!previousEpisodeData.value?.guid)
  const hasNextEpisode = computed(() => !!nextEpisodeData.value?.guid)
  let request
  let revision = 0

  function resetEpisodeNavigation() {
    revision++
    request?.controller.abort()
    request = null
    previousEpisodeData.value = nextEpisodeData.value = null
  }
  watch([uuid, contentType], resetEpisodeNavigation, { flush: 'sync' })
  onScopeDispose(resetEpisodeNavigation)

  function checkEpisodeNavigation() {
    if (contentType.value !== 'episode' || !uuid.value) return
    if (request) return request.promise
    const controller = new AbortController()
    const { signal } = controller
    const promise = episodeNeighbours(uuid.value, signal)
      .then((data) => {
        if (signal.aborted) return
        previousEpisodeData.value = data.previous_episode ?? null
        nextEpisodeData.value = data.next_episode ?? null
      })
      .catch((error) => {
        if (signal.aborted) return
        request = null
        logger.debug('Episode navigation unavailable', error)
      })
    request = { controller, promise }
    return promise
  }

  // Both PiP and the main player can reach the end before metadata arrives.
  async function navigationReady() {
    const version = revision
    await request?.promise
    return revision === version
  }

  // Navigate using the data already fetched by checkEpisodeNavigation(), so the
  // target always matches what the player controls display and no redundant
  // round-trip runs on click.
  const playPreviousEpisode = () => {
    const previousEpisode = previousEpisodeData.value

    if (previousEpisode && previousEpisode.guid) {
      router.replace({
        path: `/play/${previousEpisode.guid}`,
        query: { type: 'episode' },
      })
    } else {
      logger.debug('No previous episode available')
    }
  }

  const playNextEpisode = () => {
    const nextEpisode = nextEpisodeData.value

    if (nextEpisode && nextEpisode.guid) {
      router.replace({
        path: `/play/${nextEpisode.guid}`,
        query: { type: 'episode' },
      })
    } else {
      // No next episode available, go back
      router.back()
    }
  }

  return {
    hasPreviousEpisode,
    hasNextEpisode,
    previousEpisodeData,
    nextEpisodeData,
    checkEpisodeNavigation,
    navigationReady,
    playPreviousEpisode,
    playNextEpisode,
    resetEpisodeNavigation,
  }
}
