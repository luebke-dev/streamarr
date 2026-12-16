import { watch } from 'vue'
import { getMediaItem } from 'src/composables/useUnifiedMedia'
import { confirmPlayback } from 'src/services/mediaHandoff'

// Queue metadata is reconstructed locally. Only IDs travel between devices.
let loading = 0
export async function playMusicQueue(player, ids, index, seconds) {
  if (
    !Array.isArray(ids) ||
    !ids[index] ||
    ids.length > 500 ||
    !ids.every((id) => typeof id === 'string' && /^[a-f0-9-]{36}$/i.test(id))
  )
    return false
  const request = ++loading
  const previous = player._loadId
  const queue = ids.map((guid) => ({ guid, title: '…', needsTitle: true }))
  const guid = ids[index]
  const item = await getMediaItem(guid, {
    load_releases: false,
    load_files: false,
    load_external_ids: false,
  })
  if (request !== loading || previous !== player._loadId || !item?.title) return false
  queue[index] = { guid, title: item.title, artist: item.artist || item.parent_title || '' }
  await player.play(queue[index], queue, seconds, index)
  return player.currentTrack?.guid === guid && !player.error
}

export function syncMusic(player, ws, route) {
  const path = () => route?.value?.path || ''
  let lastQueue = ''
  return watch(
    () => [
      player.currentTrack?.guid,
      player.currentTrack?.title,
      player.isPlaying,
      player.isLoading,
      Math.floor(player.currentTime),
      Math.floor(player.duration),
      player.volume,
      player.queueIndex,
      player.queue.length,
      ws.isConnected.value,
      path(),
    ],
    () => {
      if (path().startsWith('/play/') || path().startsWith('/offline/play/')) {
        lastQueue = ''
        return
      }
      const track = player.currentTrack
      if (!track) {
        if (ws.currentPlayback?.value?.mediaType === 'audio') ws.clearPlaybackStatus()
        lastQueue = ''
        return
      }
      const playing = player.isPlaying && !player.isLoading && !player.error
      const queue = player.queue.slice(0, 500).map((t) => t.guid)
      const stamp = player.queueIndex + ':' + queue.join(',')
      const changed = stamp !== lastQueue
      lastQueue = ws.isConnected.value ? stamp : ''
      ws.updatePlaybackStatus({
        mediaGuid: track.guid,
        mediaType: 'audio',
        mediaTitle: track.title,
        isPlaying: playing,
        position: player.currentTime,
        duration: player.duration,
        volume: player.volume,
        queue: changed ? { ids: queue, index: player.queueIndex } : undefined,
      })
      if (playing && player.currentTime > 0)
        void confirmPlayback(track.guid, player.currentTime).catch(() => {})
    },
  )
}

export function controlMusic(player, command, payload) {
  if (!player.currentTrack) return false
  switch (command) {
    case 'pause':
      player.pause()
      break
    case 'resume':
      player.resume()
      break
    case 'next':
      void player.next()
      break
    case 'previous':
      void player.previous()
      break
    case 'stop':
      player.close()
      break
    case 'seek':
      if (Number.isFinite(payload.position)) player.seek(Math.max(0, payload.position))
      break
    case 'volume':
      if (Number.isFinite(payload.level)) player.setVolume(payload.level)
      break
    default:
      return false
  }
  return true
}
