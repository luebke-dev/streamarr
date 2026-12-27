import { useRouter } from 'vue-router'
import { deleteViewingHistoryItem } from 'src/features/playback/progress/historyApi'
import {
  getMediaImageUrl,
  formatEpisodeTitle,
  playbackTypeFor,
} from 'src/shared/composables/useMediaFormatters'
import { logger } from 'src/shared/utils/logger'
import { historyPosterUrl } from 'src/shared/utils/posterUrls'

export function historyMediaId(item) {
  return (
    item.song_guid ||
    item.episode_guid ||
    item.movie_guid ||
    item.media_item?.guid ||
    item.game_guid ||
    item.book_guid
  )
}

export function useViewingHistory() {
  const router = useRouter()

  function getPosterUrl(item, options = {}) {
    const overlay = historyPosterUrl(item)
    if (overlay) return overlay
    return getMediaImageUrl(item.media_item, options)
  }

  function getTitle(item, fallback = '') {
    if (item.content_type !== 'episode') {
      return item.media_item?.title || fallback
    }
    return formatEpisodeTitle({
      showTitle: item.show_title,
      seasonNumber: item.season_number,
      episodeNumber: item.episode_number,
      episodeTitle: item.media_item?.title,
      fallback,
    })
  }

  function navigateToPlay(item) {
    const contentType = playbackTypeFor(item.content_type, item.content_type)
    const guid = historyMediaId(item)
    if (guid && contentType === 'music') {
      const resumeAt = item.is_completed ? 0 : Number(item.progress_seconds || 0)
      return import('src/features/music/musicPlayback')
        .then(({ playLibraryMusic }) => playLibraryMusic({ guid }, { resumeAt }))
        .catch((error) => {
          logger.warn('Unable to resume music', error)
          return router.push('/media/' + guid)
        })
    }
    if (!guid) return
    return router.push({
      path: `/play/${guid}`,
      query: { type: contentType },
    })
  }

  async function removeItem(item, itemsRef) {
    try {
      await deleteViewingHistoryItem(item.guid)
      itemsRef.value = itemsRef.value.filter((i) => i.guid !== item.guid)
      return true
    } catch (error) {
      logger.error('Failed to remove viewing history item:', error)
      return false
    }
  }

  return { getPosterUrl, getTitle, navigateToPlay, removeItem }
}
