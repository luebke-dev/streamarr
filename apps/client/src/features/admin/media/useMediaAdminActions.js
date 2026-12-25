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
  loadMediaItem,
  isSuperuser,
  onDiscographyRefresh,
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
  let discography
  let artistRead = 0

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

  function finishDiscography(request, success) {
    if (!request || request !== discography || guid() !== request.id) return
    timers.clear(request.timer)
    discography = null
    refreshingMetadata.value = false
    if (!request.automatic) onDiscographyRefresh?.(success)
  }

  async function reloadArtist(updated) {
    const id = guid()
    if (!id || mediaItem.value.media_type !== 'ARTISTS') return
    const request = discography
    const revision = ++artistRead
    if (updated === false) return finishDiscography(request, false)
    try {
      const item = await mediaService.reloadMediaItem(id)
      if (revision !== artistRead || guid() !== id || item?.guid !== id) return
      mediaItem.value = item
      if (
        updated ||
        (item.last_metadata_updated_at && item.last_metadata_updated_at !== request?.previous)
      )
        finishDiscography(request, true)
    } catch (error) {
      logger.warn('Could not reload artist', error)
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

    if (mediaItem.value.media_type !== 'ARTISTS') {
      return changeMedia(mediaService.refreshMetadata, {
        busy: refreshingMetadata,
        onSuccess: () => timers.schedule(loadMediaItem, 2000),
      })
    }

    refreshingMetadata.value = true
    const request = { id: guid(), previous: mediaItem.value.last_metadata_updated_at, automatic }
    discography = request
    try {
      await mediaService.refreshMetadata(request.id)
      // The socket normally completes this. Recheck after a lost event or
      // while offline, without remounting the page or restarting the job.
      const delays = [5000, 10000, 20000, 30000, 30000]
      const retry = () => {
        if (request !== discography) return
        if (!delays.length) return finishDiscography(request, false)
        request.timer = timers.schedule(async () => {
          await reloadArtist()
          retry()
        }, delays.shift())
      }
      retry()
    } catch (error) {
      logger.warn('Could not refresh artist', error)
      finishDiscography(request, false)
    }
  }

  function clearAdminTimers() {
    pageRevision++
    reprobingFileId.value = null
    deletingFileId.value = null
    downloadingReleaseId.value = null
    reprobingFiles.value = false
    releaseSearch++
    artistRead++
    discography = null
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
    reloadArtist,
    clearAdminTimers,
  }
}
