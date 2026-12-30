import { useRouter } from 'vue-router'
import { usePartyStore } from 'src/features/parties/party'
import { localMediaGuid } from 'src/features/library/useMediaTypeMapping'
import { getMediaAvailability } from 'src/features/library/mediaService'
import { logger } from 'src/shared/utils/logger'
import {
  getItemType,
  getMediaImageUrl,
  playbackTypeFor,
} from 'src/shared/composables/useMediaFormatters'
import { musicPerformer } from 'src/features/music/musicTracks'

export function useMediaSection() {
  function getPosterUrl(item) {
    return getMediaImageUrl(item, { preferBackdrop: false })
  }

  function getItemSubtitle(item) {
    return ['album', 'song'].includes(getItemType(item)) ? musicPerformer(item) : ''
  }

  return { getItemType, getPosterUrl, getItemSubtitle }
}

// Both the hero and the controller shortcut must offer the same actions.
export function rowPlayback(item) {
  if (!localMediaGuid(item)) return null
  const type = playbackTypeFor(getItemType(item, null), null)
  if (type === 'game' && item.availability_status !== 'available') return null
  if (type === 'episode' && !/^episodes?$/i.test(item.media_type || item.type)) return 'show'
  return type
}

export function useMediaRowActions() {
  const router = useRouter()

  function navigateToItem(guidOrItem) {
    const guid = typeof guidOrItem === 'string' ? guidOrItem : localMediaGuid(guidOrItem)
    if (guid) return router.push('/media/' + guid)
  }

  async function playItem(item) {
    const type = rowPlayback(item)
    if (!type) return navigateToItem(item)
    const guid = localMediaGuid(item)
    if (!item.guid) item = { ...item, guid }

    if (type === 'music') {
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
        const { status, target_guid } = await getMediaAvailability(guid)
        if (
          target_guid &&
          ['available', 'downloading', 'downloadable', 'searching'].includes(status)
        )
          return router.push('/play/' + target_guid + '?type=episode')
      } catch (error) {
        logger.warn('Unable to resolve next episode', error)
      }
      return navigateToItem(item)
    }

    if (type === 'game') {
      const target = usePartyStore().selectGame(item)
      if (target) return router.push(target)
    }
    return router.push('/play/' + guid + '?type=' + type)
  }

  return { navigateToItem, playItem }
}
