import { onBeforeUnmount } from 'vue'
import { checkDownloads, offlineItem } from 'src/features/downloads/offlineLibrary'
import { localPlaybackUrl } from 'src/platform/nativeOffline'
import { isDesktopApp, isAndroidApp } from 'src/platform/runtime'
import { logger } from 'src/shared/utils/logger'

export function useOfflineSource({
  route,
  uuid,
  contentType,
  contentInfo,
  authStore,
  offlineStore,
  nativeSurfaceRequested,
}) {
  let ownedId
  let revision = 0

  function releaseOfflineSource() {
    revision++
    if (ownedId) offlineStore.releaseObjectUrl(ownedId)
    ownedId = undefined
  }

  onBeforeUnmount(releaseOfflineSource)
  const prefersOfflinePlayback = () => {
    const requested = String(route.query.offline || '').toLowerCase()
    return ['1', 'true', 'yes'].includes(requested) || navigator.onLine === false
  }

  const localOnly = () =>
    (isAndroidApp() || isDesktopApp()) &&
    (route.meta.localOnly === true || prefersOfflinePlayback())

  const tryOfflinePlayback = async (sourceId) => {
    const id = uuid.value
    const version = revision
    const current = () => version === revision && id === uuid.value
    const native =
      nativeSurfaceRequested.value ||
      isDesktopApp() ||
      (isAndroidApp() && contentType.value === 'book')
    if (!native && !prefersOfflinePlayback()) return null

    if (native) {
      const item = offlineItem(id)
      if (!item || !(await checkDownloads()) || !current()) return null
      if (sourceId && item.fileGuid && item.fileGuid !== sourceId) return null
      let warning = item.qualityWarning
      if (navigator.onLine && !localOnly() && !authStore.serverUnavailable) {
        await offlineStore.fetchManifest({ force: true })
        const entry = offlineStore.findManifestItem(id, { forDownload: true })
        if (!current() || !entry || (sourceId && entry.file_guid !== sourceId)) return null
        if (item.fileGuid && entry.file_guid === item.fileGuid && 'quality_warning' in entry) {
          warning = entry.quality_warning
        }
      }
      const localUrl = await localPlaybackUrl(item.key)
      if (!localUrl || !current() || offlineItem(id)?.key !== item.key) return null
      return {
        status: 'ready',
        direct_play: true,
        direct_file_url: localUrl,
        offlineKey: item.key,
        quality_warning: warning,
        book: item.type === 'book' ? item : null,
        duration: contentInfo.value?.duration || item.duration || 0,
        stream_info: { source: 'offline_file' },
      }
    }

    try {
      const offlineEntry = await offlineStore.createObjectUrlForMedia(id)
      if (!offlineEntry?.url) return null
      const item = offlineEntry.item || {}
      if (!current() || (sourceId && item.file_guid !== sourceId)) {
        // A late download belongs to the previous title. Keep any newer URL
        // already in use for the same title intact.
        if (ownedId !== id) offlineStore.releaseObjectUrl(id, offlineEntry.url)
        return null
      }
      ownedId = id
      return {
        status: 'ready',
        direct_play: true,
        direct_file_url: offlineEntry.url,
        quality_warning: item.quality_warning,
        duration: item.duration || contentInfo.value?.duration || 0,
        media_source_id: item.file_guid || null,
        message: 'Ready to play from offline manifest',
        stream_info: {
          source: 'offline_manifest',
          source_file: {
            file_guid: item.file_guid || null,
            file_name: item.file_name || null,
            file_size: item.file_size || null,
          },
        },
      }
    } catch (error) {
      logger.warn('[Offline] Offline playback unavailable, falling back to streaming:', error)
      return null
    }
  }

  return { prefersOfflinePlayback, localOnly, tryOfflinePlayback, releaseOfflineSource }
}
