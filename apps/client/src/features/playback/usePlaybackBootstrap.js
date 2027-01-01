import { onScopeDispose } from 'vue'
import { getMediaItem, getMediaSummary } from 'src/features/library/mediaApi'
import { logger } from 'src/shared/utils/logger'

// Warm the same scoped cache used at startup. Never create a playback token here.
export function playbackMetadata(id, prepare = false, onPreview) {
  return getMediaItem(id, {
    playback: true,
    onPreview,
    preparePlayback: prepare,
    load_files: true,
    load_releases: false,
    load_external_ids: false,
  })
}

export function usePlaybackBootstrap({
  uuid,
  contentType,
  router,
  contentInfo,
  videoDuration,
  status,
  loading,
  errorMessage,
  launchGameStream,
  fetchGamePlatforms,
  joiningGame = () => false,
  remoteGame = () => null,
  selectedResolution,
  checkEpisodeNavigation,
  checkPlaylistNavigation,
  loadFavoriteStatus,
  loadViewingHistory,
  loadSavedTrackPreferences,
  startPlayback,
  startDownloadPolling,
  t,
}) {
  let pending
  onScopeDispose(() => {
    pending = null
  }, true)

  // A remote play command may not carry a video type. Learning that the
  // selected ID is an episode must not invalidate its own pending start.
  const playbackKind = () =>
    ['movie', 'episode'].includes(contentType.value) ? 'video' : contentType.value

  async function checkContent() {
    const id = uuid.value
    const type = playbackKind()
    if (pending && pending.id === id && pending.type === type) return
    const request = { id, type }
    pending = request
    const current = () => pending === request && uuid.value === id && playbackKind() === type

    loading.value = true
    errorMessage.value = ''

    try {
      if (contentType.value === 'music') {
        const { playLibraryMusic } = await import('src/features/music/musicPlayback')
        await playLibraryMusic({ guid: id }, { current })
        if (current()) router.back()
        return
      }

      if (contentType.value === 'game') {
        // Load the game's metadata so the shared download-waiting screen can
        // show its poster/title (same PlayStatusScreen movies/episodes use).
        try {
          const item = await getMediaSummary(id)
          if (current()) contentInfo.value = item
        } catch (e) {
          logger.debug('Failed to load game metadata for play screen', e)
        }

        // A running session already owns a display. Only new games need launch options.
        if (!current()) return
        let platform = null
        if (!joiningGame()) {
          const remote = remoteGame()
          const platforms = await fetchGamePlatforms?.()
          if (!current()) return
          if (contentInfo.value?.media_type === 'GAMES' && !platforms?.length) {
            // Card shortcuts can skip the detail page. Let the shared availability
            // check start discovery before offering an empty launcher.
            const { getMediaAvailability } = await import('src/features/library/mediaService')
            const availability = await getMediaAvailability(id)
            if (!current()) return
            if (availability.status !== 'available') return router.replace('/media/' + id)
          }
          const installed = platforms?.filter(
            (item) => item.downloaded === true && item.can_launch !== false,
          )
          // Explicit launch profiles return an empty list. Never choose a
          // downloadable version or guess between multiple installations.
          if (!remote || !platforms || (platforms.length && installed.length !== 1)) {
            status.value = 'game-platform-select'
            loading.value = false
            return
          }
          // Auto fits the game viewport. A saved split layout reserves the
          // other half for video, even when the game is launched remotely.
          if (remote.resolution !== 'auto' || selectedResolution.value !== 'side-by-side') {
            selectedResolution.value = remote.resolution
          }
          platform = installed[0]?.platform ?? null
        }
        await launchGameStream(platform)
        // No ROM yet → launchGameStream set status='downloading' and the backend
        // kicked off acquisition. Start the SAME polling as movies; it relaunches
        // the game (onAvailable) once the ROM lands.
        if (current() && status.value === 'downloading' && startDownloadPolling) {
          startDownloadPolling()
        }
        return
      }

      // Show cached artwork as soon as possible. Only the complete response
      // may start playback, and only while this route still owns the request.
      const showInfo = (data) => {
        if (current()) contentInfo.value = data
        return data
      }
      const [mediaData] = await Promise.all([
        playbackMetadata(id, false, showInfo).then(showInfo),
        loadViewingHistory(),
        loadSavedTrackPreferences?.(),
      ])
      if (!current()) return
      checkEpisodeNavigation()
      checkPlaylistNavigation()
      if (request.type !== 'book') void loadFavoriteStatus()

      // Only /play can enqueue a release. Availability alone is not a running job.
      if (mediaData.files?.length) videoDuration.value = mediaData.duration || 0
      await startPlayback()
    } catch (error) {
      if (!current()) return
      logger.error('Failed to initialize playback', error)
      status.value = 'error'
      errorMessage.value = error.response?.data?.detail || t('playPage.failedToLoadContent')
      loading.value = false
    } finally {
      if (pending === request) pending = null
    }
  }

  return {
    checkContent,
  }
}
