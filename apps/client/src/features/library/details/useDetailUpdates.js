import { onBeforeUnmount } from 'vue'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'
import { logger } from 'src/shared/utils/logger'
import { getMediaItemChildren, invalidateChildren, MediaTypes } from '../mediaApi'
import { useMediaAvailability } from './useMediaAvailability'

export function useDetailUpdates({ mediaItem, children, admin, onWatchError }) {
  const { subscribe, unsubscribe, onReconnected } = useWebSocket()
  const timers = useTimeoutRegistry()
  let active
  const status = useMediaAvailability({
    mediaItem,
    subscribe,
    unsubscribe,
    getWebSocketHandler: () => active?.receive,
    onWatchError,
  })

  function stop() {
    timers.clearAll()
    status.clearAvailabilityTimers()
    if (active) {
      status.unsubscribeAvailabilityTarget(active.guid)
      unsubscribe('media_item', active.guid, active.receive)
      active = null
    }
    status.availability.value = null
  }

  // Subscribe before the initial GET. Its side effects can generate events before
  // the response itself arrives. Remember only which reads need to run again.
  function begin(guid) {
    stop()
    let ready = false
    let dirty = {}
    let childRevision = 0
    let childTimer
    const current = () => active === request
    const request = { guid, receive, current, loadChildren, finish }

    async function loadChildren(refresh = false) {
      const revision = ++childRevision
      const valid = () => current() && revision === childRevision
      if (refresh) {
        await invalidateChildren(guid)
        if (!valid()) return
      }
      let updated = false
      const onRefresh = (items) => {
        if (!valid()) return
        updated = true
        children.value = items || []
      }
      const music = [MediaTypes.ARTISTS, MediaTypes.ALBUMS].includes(mediaItem.value?.media_type)
      const cached = await getMediaItemChildren(guid, true, music ? onRefresh : undefined)
      if (valid() && !updated) children.value = cached || []
    }

    function scheduleChildren() {
      if (childTimer) return
      childTimer = timers.schedule(() => {
        childTimer = null
        if (current())
          loadChildren(true).catch((err) => logger.debug('Children refresh failed', err))
      }, 200)
    }

    function flush() {
      if (!current() || !ready || mediaItem.value?.guid !== guid) return
      const changes = dirty
      dirty = {}
      const artist = mediaItem.value.media_type === MediaTypes.ARTISTS
      if (
        changes.children ||
        (changes.reconnected && (artist || mediaItem.value.media_type === MediaTypes.ALBUMS))
      )
        scheduleChildren()
      if (changes.metadata || changes.reconnected)
        void admin.reloadMetadata(changes.updated, changes.translationFailed)
      if (changes.files) void admin.handleFilesUpdated()
      if (changes.releases) void admin.loadReleasesData()
      if (changes.downloads) void admin.loadDownloadsData()
      if (changes.availability) void status.refreshAvailability()
    }

    function receive(event, data) {
      if (!current()) return
      if (event === 'metadata_updated') {
        dirty.metadata = true
        if (typeof data?.success === 'boolean') {
          dirty.updated = data.success
          dirty.translationFailed = data.translation_failed
        }
      } else if (event === 'children_updated') {
        if (typeof data?.discography_updated === 'boolean') {
          dirty.metadata = true
          dirty.updated = data.discography_updated
        } else dirty.children = true
      } else if (event === 'reconnected') {
        dirty.availability = true
        dirty.files = true
        dirty.downloads = true
        dirty.reconnected = true
      } else if (event === 'releases_updated') {
        dirty.releases = dirty.downloads = dirty.availability = true
      } else if (event === 'files_updated' || event === 'media_available') {
        dirty.files = dirty.availability = true
      } else if (event === 'download_updated') {
        dirty.downloads = dirty.availability = true
      }
      flush()
    }

    function finish() {
      ready = true
      flush()
    }

    active = request
    subscribe('media_item', guid, receive)
    return request
  }

  const detach = onReconnected(() => active?.receive('reconnected'))
  onBeforeUnmount(() => {
    detach()
    stop()
  })
  return {
    availability: status.availability,
    toggleWatch: status.toggleWatch,
    refreshAvailability: status.refreshAvailability,
    begin,
    stop,
  }
}
