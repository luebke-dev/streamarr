import { playbackTypeFor } from 'src/shared/composables/useMediaFormatters'
import {
  startPlayback,
  getAudioFileUrl,
  getDirectFileUrl,
  getPlaylistUrl,
} from 'src/features/playback/usePlay'
import { getServerUrl } from 'src/platform/authStorage'
import { playbackMimeType } from 'src/features/playback/playbackSource'
import { remoteMusicQueue } from 'src/features/music/musicTracks'

function absoluteUrl(url) {
  if (!url) return null
  if (/^https?:\/\//i.test(url)) return url
  const baseUrl = getServerUrl(window.location.origin)
  return new URL(url, baseUrl).toString()
}

function getCastMediaUrl(playResponse) {
  if (!playResponse?.token) return null
  if (playResponse.audio_only) return getAudioFileUrl(playResponse.token)
  if (playResponse.direct_file_url) {
    return absoluteUrl(playResponse.direct_file_url)
  }
  if (playResponse.session_id && !playResponse.direct_play) {
    return absoluteUrl(getPlaylistUrl(playResponse.session_id, playResponse.token))
  }
  return absoluteUrl(getDirectFileUrl(playResponse.token))
}

async function castItem(
  remoteControlStore,
  mediaGuid,
  { title, subtitle, image, files, audio, seconds },
) {
  const playResponse = await startPlayback(
    mediaGuid,
    remoteControlStore.playbackOptionsForTarget(remoteControlStore.targetDevice),
  )
  if (playResponse?.status !== 'ready') {
    return false
  }

  const mediaUrl = getCastMediaUrl(playResponse)
  if (!mediaUrl) return false

  return await remoteControlStore.sendRemoteCommand('play', {
    media_url: mediaUrl,
    title: title || '',
    mime_type: playbackMimeType(playResponse, files, audio),
    start_position: seconds ?? playResponse.start_position ?? 0,
    artwork_url: absoluteUrl(image),
    metadata: {
      title: title || '',
      subtitle: subtitle || '',
    },
  })
}

export async function playRemoteMusicQueue(
  remoteControlStore,
  tracks,
  index = 0,
  seconds = 0,
  replaceMediaId,
  options,
) {
  const queue = remoteMusicQueue(tracks, index, options)
  if (!remoteControlStore.hasRemoteTarget || !queue) return false
  if (remoteControlStore.isNativeCastTarget(remoteControlStore.targetDevice)) {
    const selected = tracks[index]
    return castItem(remoteControlStore, selected.guid, {
      title: selected.title,
      subtitle: selected.artist,
      image: selected.albumArt,
      files: [],
      audio: true,
      seconds,
    })
  }
  const { ids, index: startIndex, ...music } = queue
  return remoteControlStore.sendPlayCommand(ids, {
    ...(Object.keys(music).length && { music }),
    playCommand: 'play_now',
    mediaType: 'audio',
    ...(replaceMediaId ? { replaceMediaId } : {}),
    startIndex,
    startPositionSeconds: seconds,
  })
}

/**
 * Cast / remote-target playback routing for the media detail page.
 *
 * Encapsulates how a play action is dispatched to a remote target: native
 * Cast devices get a resolved media URL + metadata pushed via a remote
 * command, while other remote targets receive higher-level play-media/queue
 * commands. Also exposes the play-type resolvers shared between play handlers.
 *
 * @param {Object} deps
 * @param {import('vue').Ref} deps.mediaItem
 * @param {import('vue').Ref} deps.files
 * @param {import('vue').Ref} deps.heroTitle
 * @param {import('vue').Ref} deps.heroPosterUrl
 * @param {ReturnType<typeof import("src/features/library/details/useMediaTypeFlags").useMediaTypeFlags>} deps.typeFlags
 * @param {Object} deps.remoteControlStore
 */
export function useMediaCastPlayback({
  mediaItem,
  files,
  heroTitle,
  heroPosterUrl,
  typeFlags,
  remoteControlStore,
}) {
  const { mediaType, isSong, isMusicType } = typeFlags

  function playNativeCastTarget(mediaGuid) {
    return castItem(remoteControlStore, mediaGuid, {
      title: mediaItem.value?.title,
      subtitle: heroTitle.value,
      image: heroPosterUrl.value,
      files: files.value,
      audio: isSong.value || isMusicType.value,
    })
  }

  async function playSelectedRemoteTarget(mediaGuid, playType) {
    if (!remoteControlStore.hasRemoteTarget || !mediaGuid) {
      return false
    }
    if (remoteControlStore.isNativeCastTarget(remoteControlStore.targetDevice)) {
      return await playNativeCastTarget(mediaGuid)
    }
    return await remoteControlStore.sendPlayMediaCommand(
      playType,
      mediaGuid,
      mediaItem.value?.title || '',
    )
  }

  async function playSelectedRemoteInstantMix(itemIds) {
    if (!remoteControlStore.hasRemoteTarget || itemIds.length === 0) {
      return false
    }
    if (remoteControlStore.isNativeCastTarget(remoteControlStore.targetDevice)) {
      return await playNativeCastTarget(itemIds[0])
    }
    return await remoteControlStore.sendPlayCommand(itemIds, { playCommand: 'play_instant_mix' })
  }

  // Get play type for route parameter
  function getPlayType() {
    return playbackTypeFor(mediaType.value)
  }

  function getPlayTypeForItem(item) {
    return playbackTypeFor(item?.media_type, getPlayType())
  }

  return {
    absoluteUrl,
    getCastMediaUrl,
    playNativeCastTarget,
    playSelectedRemoteTarget,
    playSelectedRemoteInstantMix,
    getPlayType,
    getPlayTypeForItem,
  }
}
