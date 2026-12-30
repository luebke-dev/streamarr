import { onBeforeUnmount, ref } from 'vue'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'
import { getMediaItem } from 'src/features/library/mediaApi'
import * as mediaService from 'src/features/library/mediaService'
import { logger } from 'src/shared/utils/logger'
import { musicTags } from 'src/features/music/musicTracks'

export function useMediaAdminActions({
  mediaItem,
  files,
  releases,
  downloads,
  externalLinks,
  loadMediaItem,
  isSuperuser,
  onMetadataRefresh,
}) {
  const refreshingMetadata = ref(false)
  const searchingReleases = ref(false)
  const reprobingFiles = ref(false)
  const reprobingFileId = ref(null)
  const deletingFileId = ref(null)
  const downloadingReleaseId = ref(null)
  const timers = useTimeoutRegistry()
  let pageRevision = 0
  let releaseTimer
  let releaseSearch = 0
  const revisions = new Map()
  let pendingRefresh
  let metadataRead = 0

  function guid() {
    return mediaItem.value?.guid
  }

  function canMutateMedia() {
    return Boolean(guid() && isSuperuser.value)
  }

  async function refreshList(target, fetchItems) {
    const id = guid()
    if (!id) return
    const revision = Symbol()
    revisions.set(target, revision)
    try {
      const items = await fetchItems(id)
      if (guid() === id && revisions.get(target) === revision) target.value = items || []
    } catch (error) {
      logger.error('Failed to refresh media details', error)
    }
  }

  function loadReleasesData() {
    releaseSearch++
    searchingReleases.value = false
    timers.clear(releaseTimer)
    return refreshList(releases, async (id) => {
      const data = await getMediaItem(id, {
        load_files: false,
        load_releases: true,
        load_external_ids: false,
      })
      return data.releases
    })
  }

  function loadDownloadsData() {
    if (isSuperuser.value) return refreshList(downloads, mediaService.getMediaDownloads)
  }

  function handleFilesUpdated() {
    return refreshList(files, async (id) => {
      const data = await getMediaItem(id, {
        load_files: true,
        load_releases: false,
        load_external_ids: false,
      })
      return data.files
    })
  }

  async function searchReleases() {
    if (!canMutateMedia()) return
    const search = ++releaseSearch
    timers.clear(releaseTimer)
    searchingReleases.value = true
    try {
      await mediaService.searchMediaReleases(guid())
      if (search === releaseSearch) releaseTimer = timers.schedule(loadReleasesData, 2000)
    } catch (err) {
      logger.error('Error searching releases:', err)
    } finally {
      if (search === releaseSearch) searchingReleases.value = false
    }
  }

  // The dialog can outlive a change of title. Let the server finish the
  // requested operation, but only update the view that started it.
  async function changeMedia(action, { busy, pending = true, onSuccess } = {}) {
    if (!canMutateMedia() || busy?.value) return
    const id = guid()
    const page = pageRevision
    const current = () => page === pageRevision && id === guid()
    const idle = busy?.value
    if (busy) busy.value = pending
    try {
      await action(id)
      if (current()) onSuccess?.()
    } catch (error) {
      logger.error('Media change failed', error.response?.status)
    } finally {
      if (busy && current()) busy.value = idle
    }
  }

  function downloadRelease(release) {
    if (!release?.guid || !release.links?.length) return
    return changeMedia((id) => mediaService.downloadMediaRelease(id, release.guid), {
      busy: downloadingReleaseId,
      pending: release.guid,
    })
  }

  function deleteRelease(release) {
    if (!release?.guid) return
    return changeMedia((id) => mediaService.deleteMediaRelease(id, release.guid), {
      onSuccess: () => {
        releases.value = releases.value.filter((item) => item.guid !== release.guid)
      },
    })
  }

  function deleteAllReleases() {
    return changeMedia(mediaService.deleteAllMediaReleases, {
      onSuccess: () => {
        releases.value = []
      },
    })
  }

  function reprobeFile(file) {
    if (!file?.guid) return
    return changeMedia((id) => mediaService.reprobeMediaFile(id, file.guid), {
      busy: reprobingFileId,
      pending: file.guid,
      onSuccess: () => timers.schedule(loadMediaItem, 3000),
    })
  }

  function deleteFile(file) {
    if (!file?.guid) return
    return changeMedia((id) => mediaService.deleteMediaFile(id, file.guid), {
      busy: deletingFileId,
      pending: file.guid,
      onSuccess: () => {
        files.value = files.value.filter((item) => item.guid !== file.guid)
      },
    })
  }

  function reprobeAllFiles() {
    return changeMedia(mediaService.reprobeAllMediaFiles, {
      busy: reprobingFiles,
      onSuccess: () => timers.schedule(loadMediaItem, 5000),
    })
  }

  function finishMetadataRefresh(request, success, translationFailed = false) {
    if (!request || request !== pendingRefresh || guid() !== request.id) return
    timers.clear(request.timer)
    pendingRefresh = null
    refreshingMetadata.value = false
    if (request.automatic) return
    if (translationFailed) onMetadataRefresh?.(false, 'translation')
    else onMetadataRefresh?.(success)
  }

  async function reloadMetadata(updated, translationFailed) {
    const id = guid()
    if (!id) return
    const request = pendingRefresh
    const revision = ++metadataRead
    if (updated === false) return finishMetadataRefresh(request, false, translationFailed)
    try {
      const item = await mediaService.reloadMediaItem(id)
      if (revision !== metadataRead || guid() !== id || item?.guid !== id) return
      const changed =
        item.last_metadata_updated_at && item.last_metadata_updated_at !== request?.previous
      if (request && !updated && !changed && !request.translating) return
      // The provider can commit the new original well before the final
      // translation. Keep the current detail intact across polls and reconnects.
      if (item.metadata_translation_status === 'pending') {
        if (request) request.translating = true
        return
      }
      if (request && item.metadata_translation_status === 'failed')
        return finishMetadataRefresh(request, false, true)
      mediaItem.value = {
        ...item,
        files: mediaItem.value.files,
        releases: mediaItem.value.releases,
      }
      if (externalLinks) externalLinks.value = item.external_links || []
      finishMetadataRefresh(request, true)
    } catch (error) {
      logger.warn('Could not reload metadata', error)
    }
  }

  function ensureDiscography() {
    const item = mediaItem.value
    if (item?.media_type !== 'ARTISTS') return
    const groups = musicTags(item).release_groups
    // Older MusicBrainz rows dropped all secondary types. An empty array
    // means the release was already checked and has no qualifiers.
    if (
      Array.isArray(groups) &&
      groups.length &&
      !groups.some((group) => group?.musicbrainz_id && !Array.isArray(group.secondary_types))
    )
      return
    if (item.external_ids?.some((link) => link.provider === 'musicbrainz_artist'))
      return refreshMetadata(true)
  }

  async function refreshMetadata(automatic = false) {
    if (!canMutateMedia() || refreshingMetadata.value) return

    refreshingMetadata.value = true
    const request = { id: guid(), previous: mediaItem.value.last_metadata_updated_at, automatic }
    pendingRefresh = request
    try {
      await mediaService.refreshMetadata(request.id)
      // The socket normally completes this. Recheck after a lost event or
      // while offline, without remounting the page or restarting the job.
      const delays = [5000, 10000, 20000, 30000, 30000]
      const retry = () => {
        if (request !== pendingRefresh) return
        // A retry after a transient model error can take several minutes.
        // After the server confirms a translation, a dropped connection is
        // inconclusive. Keep checking while this detail page is still open.
        if (!delays.length && !request.translating) return finishMetadataRefresh(request, false)
        request.timer = timers.schedule(async () => {
          await reloadMetadata()
          retry()
        }, delays.shift() ?? 30000)
      }
      retry()
    } catch (error) {
      logger.warn('Could not refresh metadata', error)
      finishMetadataRefresh(request, false)
    }
  }

  function clearAdminTimers() {
    pageRevision++
    reprobingFileId.value = null
    deletingFileId.value = null
    downloadingReleaseId.value = null
    reprobingFiles.value = false
    releaseSearch++
    metadataRead++
    pendingRefresh = null
    refreshingMetadata.value = false
    revisions.clear()
    searchingReleases.value = false
    timers.clearAll()
  }

  onBeforeUnmount(clearAdminTimers)

  return {
    refreshingMetadata,
    searchingReleases,
    reprobingFiles,
    reprobingFileId,
    deletingFileId,
    downloadingReleaseId,
    loadReleasesData,
    loadDownloadsData,
    handleFilesUpdated,
    searchReleases,
    downloadRelease,
    deleteRelease,
    deleteAllReleases,
    reprobeFile,
    reprobeAllFiles,
    deleteFile,
    refreshMetadata,
    ensureDiscography,
    reloadMetadata,
    clearAdminTimers,
  }
}
