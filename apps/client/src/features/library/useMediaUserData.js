import { computed, ref, toValue, watch } from 'vue'
import { logger } from 'src/shared/utils/logger'
import { getMediaUserData, setMediaPlayed } from './mediaService'
import { useFavorite } from './useFavorite'

// Cards and details share one read for progress, feedback and favorite state.
export function useMediaUserData(
  guid,
  favoriteTarget,
  { initial = null, includeDescription = false } = {},
) {
  const data = ref(initial)
  const favorite = useFavorite(favoriteTarget)
  const isPlayed = computed(() => Boolean(data.value?.is_played))
  const togglingPlayed = ref(false)
  const lastPlayed = computed(() => {
    const timestamp = Date.parse(data.value?.last_played_at)
    return Number.isFinite(timestamp) ? new Date(timestamp).toLocaleDateString() : null
  })
  let revision = 0
  function reset() {
    revision++
    data.value = initial
    favorite.reset()
    togglingPlayed.value = false
  }
  watch(guid, reset, { flush: 'sync' })

  async function load() {
    const id = toValue(guid)
    if (!id || togglingPlayed.value) return
    const version = ++revision
    try {
      const user = await getMediaUserData(id, { includeDescription })
      if (version !== revision || (user.media_item_guid && user.media_item_guid !== id)) return
      data.value = user
      favorite.fromUserData(user)
    } catch (error) {
      logger.debug('Could not load media user data', error)
    }
  }

  async function togglePlayed() {
    const id = toValue(guid)
    if (!id || togglingPlayed.value) return
    const version = ++revision
    togglingPlayed.value = true
    try {
      const updated = await setMediaPlayed(id, isPlayed.value)
      if (version !== revision) return
      // Keep concurrent feedback changes. The played endpoint also updates
      // position and completion, which drive the resume button.
      const {
        is_played,
        progress_percentage,
        playback_position_seconds,
        last_played_at,
        duration_seconds,
      } = updated
      data.value = {
        ...data.value,
        is_played,
        progress_percentage,
        playback_position_seconds,
        last_played_at,
        duration_seconds,
      }
    } catch (error) {
      if (version === revision) throw error
    } finally {
      if (version === revision) togglingPlayed.value = false
    }
  }
  return { data, isPlayed, lastPlayed, togglingPlayed, favorite, reset, load, togglePlayed }
}
