import { useRouter } from 'vue-router'
import { deleteViewingHistoryItem } from 'src/services/userMediaService'
import {
  getMediaImageUrl,
  formatEpisodeTitle,
  playbackTypeFor,
} from 'src/composables/useMediaFormatters'
import { logger } from 'src/utils/logger'
import { historyPosterUrl } from 'src/utils/posters'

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
    const guid =
      (contentType === 'episode' ? item.episode_guid : item.movie_guid) || item.media_item?.guid
    if (!guid) return
    router.push({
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
