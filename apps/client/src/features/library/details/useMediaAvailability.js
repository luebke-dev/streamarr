import { onBeforeUnmount, ref } from 'vue'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'
import * as mediaService from 'src/features/library/mediaService'
import { logger } from 'src/shared/utils/logger'

export function useMediaAvailability({
  mediaItem,
  subscribe,
  unsubscribe,
  getWebSocketHandler,
  onWatchError,
}) {
  const availability = ref(null)
  const retryTimers = useTimeoutRegistry()
  let pending = null
  const mutations = new Set()

  function currentGuid() {
    return mediaItem.value?.guid ? String(mediaItem.value.guid) : null
  }

  function unsubscribeAvailabilityTarget(guid = currentGuid()) {
    const targetGuid = availability.value?.target_guid
    const handler = getWebSocketHandler?.()
    if (targetGuid && targetGuid !== String(guid) && handler) {
      unsubscribe('media_item', targetGuid, handler)
    }
  }

  function refreshAvailability() {
    const guid = currentGuid()
    if (!guid) return
    if (pending?.guid === guid) {
      // A file event may arrive while the server is still returning the previous state.
      pending.again = true
      return pending.promise
    }
    const request = { guid, again: false }
    pending = request
    request.promise = loadAvailability(request)
    return request.promise
  }

  async function loadAvailability(request) {
    const { guid } = request
    retryTimers.clearAll()
    try {
      const data = await mediaService.getMediaAvailability(guid)
      if (pending !== request || currentGuid() !== guid) return
      const oldTarget = availability.value?.target_guid
      const target = data?.target_guid
      const handler = getWebSocketHandler?.()
      if (oldTarget !== target) {
        unsubscribeAvailabilityTarget(guid)
        if (target && target !== guid && handler) subscribe('media_item', target, handler)
      }
      availability.value = data
    } catch (err) {
      logger.warn('Failed to refresh availability:', err)
    } finally {
      if (pending === request) {
        pending = null
        if (currentGuid() === guid) {
          if (request.again) retryTimers.schedule(refreshAvailability, 0)
          else if (['searching', 'downloading'].includes(availability.value?.status)) {
            retryTimers.schedule(refreshAvailability, 5000)
          } else if (
            availability.value?.installation?.state === 'waiting' ||
            availability.value?.installation?.restriction === 'no_build_seat'
          ) {
            retryTimers.schedule(refreshAvailability, 30000)
          }
        }
      }
    }
  }

  async function toggleWatch() {
    const guid = currentGuid()
    const current = availability.value
    if (!guid || !current) return
    const target = String(current.target_guid || guid)
    if (mutations.has(target)) return
    mutations.add(target)
    try {
      const data = await mediaService.setMediaWatch(target, !current.is_watched)
      if (
        currentGuid() === guid &&
        String(availability.value?.target_guid || guid) === target &&
        availability.value
      ) {
        availability.value.is_watched = data.is_watched
        if (pending?.guid === guid) pending.again = true
      }
    } catch (err) {
      logger.error('Error updating availability request:', err)
      if (currentGuid() !== guid) return
      onWatchError?.(err.response?.status)
      if (err.response?.status === 409) await refreshAvailability()
    } finally {
      mutations.delete(target)
    }
  }

  function clearAvailabilityTimers() {
    pending = null
    retryTimers.clearAll()
  }

  onBeforeUnmount(clearAvailabilityTimers)

  return {
    availability,
    refreshAvailability,
    toggleWatch,
    clearAvailabilityTimers,
    unsubscribeAvailabilityTarget,
  }
}
