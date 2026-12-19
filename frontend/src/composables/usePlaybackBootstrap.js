import { getMediaItem } from 'src/composables/useUnifiedMedia'
import { logger } from 'src/utils/logger'

// Warm the same scoped cache used at startup. Never create a playback token here.
export function playbackMetadata(id, prepare = false) {
  return getMediaItem(id, {
    playback: true,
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
  checkEpisodeNavigation,
  checkPlaylistNavigation,
  loadFavoriteStatus,
  loadViewingHistory,
  loadSavedTrackPreferences,
  startPlayback,
  resetDownloadProgress,
  startDownloadPolling,
  t,
}) {
  let pending

  async function checkContent() {
    const id = uuid.value
    if (pending && pending.id === id && pending.type === contentType.value) return
    const request = { id, type: contentType.value }
    pending = request
    const current = () =>
      pending === request && uuid.value === id && contentType.value === request.type

    loading.value = true
    errorMessage.value = ''

    try {
      if (contentType.value === 'music') {
        const { useAudioPlayerStore } = await import('stores/audioPlayer')
        const audioPlayer = useAudioPlayerStore()
        const mediaData = await getMediaItem(id, {
          load_files: true,
          load_releases: false,
          load_external_ids: false,
        })
        if (!current()) return
        audioPlayer.play({ guid: id, title: mediaData.title, ...mediaData })
        router.back()
        return
      }

      if (contentType.value === 'game') {
        // Load the game's metadata so the shared download-waiting screen can
        // show its poster/title (same PlayStatusScreen movies/episodes use).
        try {
          const item = await getMediaItem(id, {
            load_files: false,
            load_releases: false,
            load_external_ids: false,
          })
          if (current()) contentInfo.value = item
        } catch (e) {
          logger.debug('Failed to load game metadata for play screen', e)
        }

        // Let the player pick a platform/version when the game offers more than
        // one (e.g. N64 ROM vs PC port); otherwise launch straight away.
        if (!current()) return
        const platforms = fetchGamePlatforms ? await fetchGamePlatforms() : []
        if (!current()) return
        if (Array.isArray(platforms) && platforms.length > 1) {
          status.value = 'game-platform-select'
          loading.value = false
          return
        }
        await launchGameStream(platforms?.[0]?.platform ?? null)
        // No ROM yet → launchGameStream set status='downloading' and the backend
        // kicked off acquisition. Start the SAME polling as movies; it relaunches
        // the game (onAvailable) once the ROM lands.
        if (current() && status.value === 'downloading' && startDownloadPolling) {
          startDownloadPolling()
        }
        return
      }

      const [mediaData] = await Promise.all([
        playbackMetadata(id),
        loadViewingHistory(),
        loadSavedTrackPreferences?.(),
      ])
      if (!current()) return
      contentInfo.value = mediaData
      checkEpisodeNavigation()
      checkPlaylistNavigation()
      if (request.type !== 'book') void loadFavoriteStatus()

      const hasFiles = mediaData.files && mediaData.files.length > 0

      if (hasFiles) {
        videoDuration.value = mediaData.duration || 0
        await startPlayback()
      } else if (mediaData.availability === 'downloadable') {
        status.value = 'downloading'
        resetDownloadProgress()
        loading.value = false
        startDownloadPolling()
      } else {
        await startPlayback()
      }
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
