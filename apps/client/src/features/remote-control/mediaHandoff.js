import { api } from 'src/shared/api/client'
import { MAX_REMOTE_TRACKS } from 'src/features/music/musicTracks'

const endpoint = (device) => '/api/devices/by-id/' + encodeURIComponent(device.device_id)
async function sourceSession(device) {
  if (!device.game_session_id) return (await api.get(endpoint(device) + '/session')).data
  // A companion has a game session and its own playback ID, not a device ID.
  const { activeCompanion, ownGame } = await import('src/features/gaming/sessions/gameSessions')
  const session = await ownGame(device.game_session_id)
  const media = activeCompanion(session?.context)
  if (!session?.devices || !media?.playback_id || media.playback_id !== device.playback_id)
    return null
  return {
    now_playing: {
      media_guid: media.guid,
      media_type: media.kind === 'song' ? 'audio' : media.kind,
      position_seconds: Math.floor(media.position + session.context.media_age_seconds),
      is_playing: true,
    },
  }
}

async function nowPlaying(device) {
  return (await sourceSession(device))?.now_playing
}

async function stopSource(device, guid, command) {
  if (device.game_session_id) {
    if (!device.playback_id) return false
    const base = '/api/devices/game/' + encodeURIComponent(device.game_session_id)
    await api.delete(base + '/companion/' + encodeURIComponent(device.playback_id), {
      params: { media_guid: guid },
    })
  } else {
    await api.post(endpoint(device) + '/commands', {
      command,
      payload: { expected_media_guid: guid },
    })
  }
  return true
}

export function stopPlayback(device, guid) {
  return stopSource(device, guid, 'stop')
}

// Only pause the source after the receiving player has reported the right
// media and position. Never issue a stop based solely on a successful POST.
export async function sendPlayback(remote, device, guid, position, signal, queue = null) {
  const start = Math.max(0, Math.floor(position || 0))
  if (signal.aborted) return false
  const options = { startPositionSeconds: start }
  if (queue) {
    if (queue.ids[queue.index] !== guid || queue.ids.length > MAX_REMOTE_TRACKS) return false
    const { order, repeat, radio_seed, local_only } = queue
    const music = { order, repeat, radio_seed, local_only }
    Object.assign(options, { startIndex: queue.index, mediaType: 'audio' })
    if (Object.values(music).some(Boolean)) options.music = music
  }
  const before = await nowPlaying(device)
  if (signal.aborted) return false
  const sentAt = Date.now()
  if (!(await remote.sendPlayCommand(queue?.ids || [guid], options, device))) return false
  for (let i = 0; i < 20 && !signal.aborted; i++) {
    await new Promise((resolve) => setTimeout(resolve, 750))
    if (signal.aborted) return false
    const now = await nowPlaying(device).catch(() => null)
    const elapsed = (Date.now() - sentAt) / 1000
    if (elapsed > 20) return false
    if (
      now?.media_guid === guid &&
      now.is_playing &&
      now.position_seconds <= start + elapsed + 3 &&
      now.position_seconds > start &&
      (!before?.is_playing ||
        before.media_guid !== guid ||
        before.position_seconds !== now.position_seconds)
    )
      return !signal.aborted
  }
  return false
}

let pending
let revision = 0
export async function receivePlayback(device, router, expectedGuid = null, sameOwner = () => true) {
  const request = ++revision
  pending = null
  const data = await sourceSession(device)
  const playing = data?.now_playing
  if (
    request !== revision ||
    !sameOwner() ||
    !playing?.media_guid ||
    (expectedGuid && (!playing.is_playing || playing.media_guid !== expectedGuid)) ||
    !['episode', 'movie', 'audio', 'music', 'audiobook'].includes(playing.media_type)
  )
    return false
  const start = playing.position_seconds || 0
  const guid = playing.media_guid
  const chapter = playing.media_type === 'audiobook' ? playing.media_source_id : null
  const transfer = { device, guid, start, chapter, at: Date.now(), sameOwner }
  pending = transfer
  try {
    let ok
    if (['audio', 'music'].includes(playing.media_type)) {
      const { playMusicQueue } = await import('src/features/music/musicConnect')
      const { useAudioPlayerStore } = await import('src/features/music/audioPlayer')
      if (transfer !== pending || !sameOwner()) return false
      const ids = data.queue_state?.items?.map((item) => item.media_guid) || []
      const index = data.queue_state?.current_index
      const { order, repeat_mode, radio_seed, local_only } = data.queue_state || {}
      const music = { order, repeat: repeat_mode, radio_seed, local_only }
      const settings = Object.values(music).some(Boolean) ? ['play_now', music] : []
      const current = () => transfer === pending && sameOwner()
      ok =
        ids[index] === guid
          ? await playMusicQueue(useAudioPlayerStore(), ids, index, start, current, ...settings)
          : await playMusicQueue(useAudioPlayerStore(), [guid], 0, start, current)
    } else {
      ok = !(await router.push({
        path: '/play/' + guid,
        query: {
          type: playing.media_type === 'audiobook' ? 'book' : playing.media_type,
          ...(chapter ? { media_source_id: chapter } : {}),
          t: String(start),
        },
      }))
    }
    if (!ok && transfer === pending) pending = null
    return ok
  } catch (error) {
    if (transfer === pending) pending = null
    throw error
  }
}
export async function confirmPlayback(guid, position, chapter = null) {
  const old = pending
  if (!old || old.guid !== guid || old.checking || !Number.isFinite(position)) return
  if (old.chapter && chapter !== old.chapter) return
  const elapsed = (Date.now() - old.at) / 1000
  if (elapsed > 45 || !old.sameOwner()) {
    pending = null
    return
  }
  if (position <= old.start || position > old.start + elapsed + 5) return
  old.checking = true
  let playing
  try {
    playing = await nowPlaying(old.device)
  } catch {
    // A transient session read failure must not latch the transfer forever.
    old.checking = false
    return
  }
  if (pending !== old) return
  pending = null
  if (
    old.sameOwner() &&
    playing?.media_guid === guid &&
    (!old.chapter || old.chapter === playing.media_source_id) &&
    playing.is_playing &&
    Math.abs(playing.position_seconds - old.start) <= elapsed + 5 &&
    Date.now() - old.at < 45000
  )
    await stopSource(old.device, guid, 'pause')
}
