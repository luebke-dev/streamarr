import { api } from 'src/boot/axios'

const endpoint = (device) => '/api/devices/by-id/' + encodeURIComponent(device.device_id)
async function nowPlaying(device) {
  return (await api.get(endpoint(device) + '/session')).data?.now_playing
}

// Only pause the source after the receiving player has reported the right
// media and position. Never issue a stop based solely on a successful POST.
export async function sendPlayback(remote, device, guid, position, signal) {
  const start = Math.max(0, Math.floor(position))
  const before = await nowPlaying(device)
  if (signal.aborted) return false
  remote.setTargetDevice(device)
  if (!(await remote.sendPlayCommand([guid], { startPositionSeconds: start }))) return false
  for (let i = 0; i < 20 && !signal.aborted; i++) {
    await new Promise((resolve) => setTimeout(resolve, 750))
    if (signal.aborted) return false
    const now = await nowPlaying(device)
    if (
      now?.media_guid === guid &&
      now.is_playing &&
      Math.abs(now.position_seconds - start) < 20 &&
      (!before?.is_playing ||
        before.media_guid !== guid ||
        before.position_seconds !== now.position_seconds)
    )
      return !signal.aborted
  }
  return false
}

let pending
export async function receivePlayback(device, router) {
  const playing = await nowPlaying(device)
  if (!playing?.media_guid || !['episode', 'movie', 'audio'].includes(playing.media_type))
    return false
  pending = { device, guid: playing.media_guid, until: Date.now() + 45000 }
  const failure = await router.push({
    path: '/play/' + playing.media_guid,
    query: { type: playing.media_type, t: String(playing.position_seconds || 0) },
  })
  if (failure) pending = null
  return !failure
}
export async function confirmPlayback(guid) {
  const old = pending
  pending = null
  if (!old || old.guid !== guid || Date.now() > old.until) return
  const playing = await nowPlaying(old.device)
  if (playing?.media_guid === guid && playing.is_playing)
    await api.post(endpoint(old.device) + '/commands', { command: 'pause', payload: {} })
}
