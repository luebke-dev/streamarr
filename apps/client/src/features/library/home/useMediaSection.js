import { useRouter } from 'vue-router'
import { usePartyStore } from 'src/features/parties/party'
import { getShowResume } from 'src/features/playback/progress/historyApi'
import { getMediaItemChildren } from 'src/features/library/mediaApi'
import { logger } from 'src/shared/utils/logger'
import {
  getItemType,
  getMediaImageUrl,
  formatYear,
  libraryForType,
} from 'src/shared/composables/useMediaFormatters'
import { musicPerformer } from 'src/features/music/musicTracks'

export function useMediaSection() {
  function getPosterUrl(item) {
    return getMediaImageUrl(item, { preferBackdrop: false })
  }

  function getItemSubtitle(item) {
    if (['album', 'song'].includes(getItemType(item))) {
      const byline = musicPerformer(item)
      if (byline) return byline
    }
    const date = item.release_date || item.first_air_date
    return date ? formatYear(date) : ''
  }

  return { getItemType, getPosterUrl, getItemSubtitle }
}

export function useMediaRowActions() {
  const router = useRouter()

  function navigateToItem(guidOrItem) {
    const guid =
      typeof guidOrItem === 'string'
        ? guidOrItem
        : guidOrItem.guid || (guidOrItem.in_library && guidOrItem.id)
    if (!guid) return
    router.push(`/media/${guid}`)
  }

  async function playItem(item) {
    if (!item || !item.guid) return

    if (/^episodes?$/i.test(item.media_type || item.type)) {
      router.push('/play/' + item.guid + '?type=episode')
      return
    }
    const type = getItemType(item)

    if (libraryForType(type) === 'MUSIC') {
      try {
        const { playLibraryMusic } = await import('src/features/music/musicPlayback')
        if (!(await playLibraryMusic(item))) navigateToItem(item)
      } catch (error) {
        logger.warn('Unable to play this music selection', error)
        navigateToItem(item)
      }
      return
    }

    if (type === 'show') {
      try {
        const resumeData = await getShowResume(item.guid)
        if (resumeData?.episode?.guid) {
          router.push(`/play/${resumeData.episode.guid}?type=episode`)
          return
        }
      } catch {
        // fallback below
      }

      try {
        const seasons = (await getMediaItemChildren(item.guid, true)) || []
        if (seasons.length === 0) {
          return
        }
        const firstSeason = seasons.find((s) => s.sequence_number === 1) || seasons[0]
        const episodes = (await getMediaItemChildren(firstSeason.guid, true)) || []
        if (episodes.length === 0) {
          return
        }
        const firstEpisode = episodes.find((e) => e.sequence_number === 1) || episodes[0]
        router.push(`/play/${firstEpisode.guid}?type=episode`)
      } catch (err) {
        logger.error('Error starting show playback:', err)
      }
      return
    }

    if (type === 'game') {
      const target = usePartyStore().selectGame(item)
      if (target) return router.push(target)
    }
    const playType = type === 'game' ? 'game' : 'movie'
    router.push(`/play/${item.guid}?type=${playType}`)
  }

  return { navigateToItem, playItem }
}
