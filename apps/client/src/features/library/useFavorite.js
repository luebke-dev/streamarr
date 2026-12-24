import { ref, toValue, watch } from 'vue'
import { api } from 'src/shared/api/client'
import { invalidateApiCache } from 'src/shared/api/responseCache'
import { logger } from 'src/shared/utils/logger'

// The target may be a parent show rather than the displayed episode.
export function useFavorite(targetSource) {
  const isFavorited = ref(false)
  const monitored = ref(false)
  const toggling = ref(false)
  let request = 0

  function setStatus(favorite, monitor) {
    isFavorited.value = Boolean(favorite)
    monitored.value = Boolean(monitor)
  }
  function reset() {
    request++
    toggling.value = false
    setStatus(false, false)
  }
  watch([() => toValue(targetSource)?.guid, () => toValue(targetSource)?.typePrefix], reset, {
    flush: 'sync',
  })

  async function update(toggle) {
    const target = toValue(targetSource)
    if (!target?.guid || !target.typePrefix || toggling.value) return false
    const id = ++request
    const path = `/api/favorites/${target.typePrefix}/${target.guid}`
    toggling.value = toggle
    try {
      const { data } = toggle ? await api.post(path) : await api.get(path + '/status')
      if (toggle)
        invalidateApiCache(['/api/favorites', '/api/page-layouts/', '/api/media/' + target.guid])
      if (id !== request) return false
      setStatus(data.is_favorited, data.monitored)
      return true
    } catch (error) {
      logger.error('Favorite request failed', error)
      return false
    } finally {
      if (id === request) toggling.value = false
    }
  }

  return {
    isFavorited,
    monitored,
    toggling,
    reset,
    checkStatus: () => update(false),
    toggle: () => update(true),
    // A media user-data response already includes the favorite status.
    fromUserData: (data) => setStatus(data.is_favorite, data.favorite_monitored),
  }
}
