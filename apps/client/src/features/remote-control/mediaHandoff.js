import { api } from 'src/shared/api/client'
import { MAX_REMOTE_TRACKS } from 'src/features/music/musicTracks'

const endpoint = (device) => '/api/devices/by-id/' + encodeURIComponent(device.device_id)
async function nowPlaying(device) {
  return (await api.get(endpoint(device) + '/session')).data?.now_playing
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
export async function receivePlayback(device, router, expectedGuid = null) {
  const request = ++revision
  pending = null
  const { data } = await api.get(endpoint(device) + '/session')
  const playing = data?.now_playing
  if (
    request !== revision ||
    !playing?.media_guid ||
    (expectedGuid && (!playing.is_playing || playing.media_guid !== expectedGuid)) ||
    !['episode', 'movie', 'audio', 'music'].includes(playing.media_type)
  )
    return false
  const start = playing.position_seconds || 0
  const guid = playing.media_guid
  const transfer = { device, guid, start, at: Date.now() }
  pending = transfer
  try {
    let ok
    if (['audio', 'music'].includes(playing.media_type)) {
      const { playMusicQueue } = await import('src/features/music/musicConnect')
      const { useAudioPlayerStore } = await import('src/features/music/audioPlayer')
      if (transfer !== pending) return false
      const ids = data.queue_state?.items?.map((item) => item.media_guid) || []
      const index = data.queue_state?.current_index
      const { order, repeat_mode, radio_seed, local_only } = data.queue_state || {}
      const music = { order, repeat: repeat_mode, radio_seed, local_only }
      const settings = Object.values(music).some(Boolean) ? [undefined, 'play_now', music] : []
      ok =
        ids[index] === guid
          ? await playMusicQueue(useAudioPlayerStore(), ids, index, start, ...settings)
          : await playMusicQueue(useAudioPlayerStore(), [guid], 0, start)
    } else {
      ok = !(await router.push({
        path: '/play/' + guid,
        query: { type: playing.media_type, t: String(start) },
      }))
    }
    if (!ok && transfer === pending) pending = null
    return ok
  } catch (error) {
    if (transfer === pending) pending = null
    throw error
  }
}
export async function confirmPlayback(guid, position) {
  const old = pending
  if (!old || old.guid !== guid || old.checking || !Number.isFinite(position)) return
  const elapsed = (Date.now() - old.at) / 1000
  if (elapsed > 45) {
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
    playing?.media_guid === guid &&
    playing.is_playing &&
    Math.abs(playing.position_seconds - old.start) <= elapsed + 5 &&
    Date.now() - old.at < 45000
  )
    await api.post(endpoint(old.device) + '/commands', { command: 'pause', payload: {} })
}
