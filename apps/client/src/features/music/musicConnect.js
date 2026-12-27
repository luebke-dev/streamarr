import { computed, watch } from 'vue'
import { getMediaItem } from 'src/features/library/mediaApi'
import { confirmPlayback } from 'src/features/remote-control/mediaHandoff'
import {
  MAX_REMOTE_TRACKS,
  audioMediaId,
  playerTrack,
  queueOptions,
  remoteMusicQueue,
} from 'src/features/music/musicTracks'

// The session and playlist APIs describe an ordered queue in different shapes.
export function musicQueueIds(command, payload) {
  if (command === 'play_command' && payload?.media_type === 'audio') {
    return payload.item_ids || []
  }
  if (command !== 'play_queue' || !Array.isArray(payload?.items) || !payload.items.length)
    return null
  return payload.items.every((item) => ['music', 'audio'].includes(item?.media_type))
    ? payload.items.map((item) => item.media_guid)
    : null
}

// Queue metadata is reconstructed locally. Only IDs travel between devices.
let loading = 0
export async function playMusicQueue(
  player,
  ids,
  index,
  seconds,
  beforePlay,
  mode = 'play_now',
  options,
) {
  if (
    !Array.isArray(ids) ||
    !Number.isInteger(index) ||
    !ids[index] ||
    ids.length > MAX_REMOTE_TRACKS ||
    !ids.every((id) => typeof id === 'string' && /^[a-f0-9-]{36}$/i.test(id))
  )
    return false
  const request = ++loading
  const previous = player._loadId
  const source = options?.local_only ? { localOnly: true } : {}
  const queue = ids.map((guid) => ({ guid, title: '…', needsTitle: true, ...source }))
  const guid = ids[index]
  const item = await getMediaItem(guid, {
    load_releases: false,
    load_files: false,
    load_external_ids: false,
  })
  const current = () => request === loading && previous === player._loadId
  if (!current() || !item?.title || item.media_type !== 'SONGS') return false
  queue[index] = { ...playerTrack({ ...item, guid }), ...source }
  if (beforePlay && (!(await beforePlay(item)) || !current())) return false
  if (mode === 'play_next' || mode === 'play_last') {
    if (!player.currentTrack || player.currentTrack.bookGuid) return false
    player.addToQueue(queue.slice(index), mode === 'play_next')
    return true
  }
  if (mode === 'play_shuffle' && !player.shuffle) player.toggleShuffle()
  await player.play(queue[index], queue, seconds, index, ...(options ? [options] : []))
  return player.currentTrack?.guid === guid && !player.error
}

// A paused track is still controllable. A finished queue must disappear from
// both Android and other devices, without flickering during a normal advance.
export function musicPlaybackState(player) {
  if (player.error) return 'stopped'
  if (player.isLoading && player.requestedTrack) {
    return player.statusMessage ? 'stopped' : 'switching'
  }
  if (!player.currentTrack) return 'stopped'
  if (!player._audio?.ended) return 'active'
  const repeating = player.repeat === 'one' && !player.currentTrack.bookGuid
  return player.hasNext || repeating ? 'switching' : 'stopped'
}

export function syncMusic(player, ws, route, auth) {
  // A queued retry, a pending selection or a previous user's media URL must
  // not survive logout on a shared device.
  const stopOwner = watch(
    () => auth?.user?.guid,
    (owner, previous) => {
      if (previous && owner !== previous) player.close({ report: false })
    },
    { flush: 'sync' },
  )
  const stopOptions = watch(
    [() => auth?.user?.guid, () => auth?.playbackPreferences],
    ([owner, prefs]) => player.configureMusic?.(owner ? prefs : null),
    { immediate: true },
  )
  const stopLoad = watch(
    () => player.isVisible && auth?.user?.guid,
    (owner) => {
      if (owner && !auth.playbackPreferences) void auth.fetchPlaybackPreferences?.().catch(() => {})
    },
    { immediate: true },
  )
  const path = () => route?.value?.path || ''
  const currentQueue = computed(() =>
    player.currentTrack?.bookGuid
      ? null
      : remoteMusicQueue(player.queue, player.queueIndex, queueOptions(player)),
  )
  let lastQueue = null
  const stopStatus = watch(
    [
      () => player.currentTrack?.guid,
      () => player.currentTrack?.title,
      () => player.isPlaying,
      () => player.isLoading,
      () => player.statusMessage,
      () => player.error,
      () => player.requestedTrack,
      () => Math.floor(player.currentTime),
      () => Math.floor(player.duration),
      () => player.volume,
      () => player.queueIndex,
      currentQueue,
      ws.isConnected,
      path,
    ],
    () => {
      if (path().startsWith('/play/')) {
        lastQueue = null
        return
      }
      const state = musicPlaybackState(player)
      if (state === 'switching') return
      if (state === 'stopped') {
        if (['audio', 'audiobook'].includes(ws.currentPlayback?.value?.mediaType))
          ws.clearPlaybackStatus()
        lastQueue = null
        return
      }
      const track = player.currentTrack
      const playing = player.isPlaying && !player.isLoading
      const queue = currentQueue.value
      const changed = queue !== lastQueue
      lastQueue = ws.isConnected.value ? queue : null
      ws.updatePlaybackStatus({
        mediaGuid: audioMediaId(track),
        mediaType: track.bookGuid ? 'audiobook' : 'audio',
        ...(track.bookGuid ? { mediaSourceId: track.guid } : {}),
        mediaTitle: track.title,
        isPlaying: playing,
        position: player.currentTime,
        duration: player.duration,
        volume: player.volume,
        queue: changed && queue ? queue : undefined,
      })
      if (playing && player.currentTime > 0)
        void confirmPlayback(
          audioMediaId(track),
          player.currentTime,
          track.bookGuid ? track.guid : null,
        ).catch(() => {})
    },
  )
  return () => {
    stopOwner()
    stopOptions()
    stopLoad()
    stopStatus()
  }
}

export function controlMusic(player, command, payload) {
  if (!player.currentTrack) return false
  if (
    payload?.expected_media_guid &&
    payload.expected_media_guid !== audioMediaId(player.currentTrack)
  )
    return false
  switch (command) {
    case 'playback_options':
      if (Number.isInteger(payload.sleep_minutes)) player.setSleepTimer(payload.sleep_minutes)
      if (!player.currentTrack.bookGuid) {
        if (typeof payload.shuffle === 'boolean' && player.shuffle !== payload.shuffle)
          player.toggleShuffle()
        if (payload.repeat) player.setRepeat(payload.repeat)
      }
      break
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
      void player.previous({ skip: true })
      break
    case 'stop':
      player.close()
      break
    case 'seek':
      if (Number.isFinite(payload.position)) player.seek(Math.max(0, payload.position))
      break
    case 'mute':
      player.toggleMute()
      break
    case 'volume':
      if (Number.isFinite(payload.level)) player.setVolume(payload.level)
      break
    default:
      return false
  }
  return true
}
