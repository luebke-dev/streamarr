import { ref, watch } from 'vue'
import { useMediaAdminActions } from 'src/features/admin/media/useMediaAdminActions'
import { libraryForType } from 'src/shared/composables/useMediaFormatters'
import { logger } from 'src/shared/utils/logger'
import { getMediaItem, MediaTypes } from '../mediaApi'
import { useMediaUserData } from '../useMediaUserData'
import { useDetailUpdates } from './useDetailUpdates'
import { useMediaTypeFlags } from './useMediaTypeFlags'

const parentFields = { load_files: false, load_releases: false, load_external_ids: false }

export function useDetailData(
  guid,
  { isSuperuser, onWatchError, onMetadataRefresh, selectDefault },
) {
  const loading = ref(false)
  const preview = ref(null)
  const errorKey = ref(null)
  const mediaItem = ref(null)
  const parentItem = ref(null)
  const showItem = ref(null)
  const files = ref([])
  const children = ref([])
  const releases = ref([])
  const externalLinks = ref([])
  const downloads = ref([])
  const typeFlags = useMediaTypeFlags({ mediaItem, children })
  const { mediaType, isSeason, isEpisode } = typeFlags

  function getFavoriteTarget() {
    const item = mediaItem.value
    if (isSeason.value || isEpisode.value) {
      const showGuid = showItem.value?.guid || (isSeason.value ? item?.parent_guid : null)
      return { typePrefix: 'shows', guid: showGuid || item?.guid }
    }
    return { typePrefix: libraryForType(mediaType.value)?.toLowerCase(), guid: item?.guid }
  }

  const userState = useMediaUserData(guid, getFavoriteTarget, { initial: {} })
  const admin = useMediaAdminActions({
    mediaItem,
    files,
    releases,
    downloads,
    externalLinks,
    loadMediaItem,
    isSuperuser,
    onMetadataRefresh,
  })
  const updates = useDetailUpdates({ mediaItem, children, admin, onWatchError })

  async function loadParents(parentGuid, request) {
    try {
      const parent = await getMediaItem(parentGuid, parentFields)
      if (!request.current()) return
      parentItem.value = parent
      const show = parent.parent_guid
        ? await getMediaItem(parent.parent_guid, parentFields)
        : parent
      if (request.current()) showItem.value = show
    } catch (error) {
      if (request.current()) logger.warn('Could not load parent hierarchy', error)
    }
  }

  function reset() {
    admin.clearAdminTimers()
    userState.reset()
    mediaItem.value = null
    preview.value = null
    errorKey.value = null
    parentItem.value = null
    showItem.value = null
    files.value = []
    releases.value = []
    children.value = []
    downloads.value = []
    externalLinks.value = []
  }

  async function loadMediaItem() {
    reset()
    const id = guid.value
    if (!id) {
      updates.stop()
      loading.value = false
      errorKey.value = 'common.noIdProvided'
      return
    }

    loading.value = true
    const request = updates.begin(id)
    try {
      const data = await getMediaItem(id, {
        onPreview(item) {
          if (request.current() && item?.guid === id) preview.value = item
        },
      })
      if (!request.current()) return
      if (data?.guid !== id) throw new Error('Unexpected detail response')
      if (data.media_type === MediaTypes.GAMES && data.game_editions?.length > 1) {
        const preferred = data.game_editions[0]
        const current = data.game_editions.find((v) => v.guid === id)
        if (preferred.installed && current && !current.installed) {
          const redirected = selectDefault?.(preferred.guid)
          if (redirected) return await redirected
        }
      }
      mediaItem.value = data
      files.value = data.files || []
      releases.value = data.releases || []
      externalLinks.value = data.external_links || []

      if (data.media_type === MediaTypes.ARTISTS) void admin.ensureDiscography()
      if (
        [MediaTypes.SHOWS, MediaTypes.SEASONS, MediaTypes.ARTISTS, MediaTypes.ALBUMS].includes(
          data.media_type,
        )
      ) {
        await request.loadChildren()
        if (!request.current()) return
      }
      if (data.parent_guid) {
        await loadParents(data.parent_guid, request)
        if (!request.current()) return
      }
      await Promise.all([
        updates.refreshAvailability(),
        userState.load(),
        admin.loadDownloadsData(),
      ])
      if (request.current()) request.finish()
    } catch (err) {
      if (!request.current()) return
      logger.error('Error loading media item:', err)
      errorKey.value = 'common.failedToLoadDetails'
    } finally {
      if (request.current()) {
        loading.value = false
        if (errorKey.value) updates.stop()
      }
    }
  }

  watch(guid, loadMediaItem, { immediate: true })
  return {
    loading,
    preview,
    errorKey,
    mediaItem,
    parentItem,
    showItem,
    files,
    releases,
    externalLinks,
    downloads,
    children,
    typeFlags,
    userState,
    admin,
    loadMediaItem,
    availability: updates.availability,
    toggleWatch: updates.toggleWatch,
    refreshAvailability: updates.refreshAvailability,
  }
}
