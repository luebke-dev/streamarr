import { api } from 'boot/axios'

// Lightrays game-streaming API. Kept in the services layer so components and
// composables don't import `boot/axios` directly (see eslint.config.js — the
// data layer is the one place allowed to talk to axios).

/**
 * Launch a game-streaming session for a media item.
 * @returns the response payload (session_id, ws_ticket, websocket_url, ice_servers, …)
 */
export async function launchGameSession(
  mediaGuid,
  { width, height, fps = 60, bitrateKbps = 10000, platform = null } = {},
) {
  const response = await api.post(`/api/lightrays/launch/${mediaGuid}`, {
    width,
    height,
    fps,
    bitrate_kbps: bitrateKbps,
    platform,
  })
  return response.data
}

/**
 * List the platforms a game can be played on (N64, PC, …) with per-platform
 * download/availability status, for the player's version picker.
 */
export async function getGamePlatforms(mediaGuid) {
  const response = await api.get(`/api/lightrays/platforms/${mediaGuid}`)
  return response.data
}

/** Stop a running game-streaming session. */
export function stopGameSession(sessionId) {
  return api.post('/api/lightrays/stop', { session_id: sessionId })
}

export async function renewGameTicket(sessionId) {
  const response = await api.post(
    '/api/lightrays/reconnect',
    { session_id: sessionId },
    { timeout: 3500 },
  )
  return response.data
}

export async function attachGameSession(mediaId, { session_id, mode, width, height, resume }) {
  if (!['join', 'takeover'].includes(mode)) throw new Error('Invalid session action')
  return (
    await api.post('/api/lightrays/reconnect', {
      session_id,
      mode,
      ...(resume ? { resume: true } : {}),
      media_id: mediaId,
      width,
      height,
    })
  ).data
}

export async function gameGpuPercent(sessionId) {
  const { data } = await api.get('/api/lightrays/stats/' + encodeURIComponent(sessionId), {
    timeout: 3000,
  })
  return Number.isFinite(data?.gpu_percent) ? data.gpu_percent : null
}

export async function gamePreflight(mediaId) {
  const { data } = await api.post('/api/lightrays/preflight/' + encodeURIComponent(mediaId), null, {
    timeout: 3500,
  })
  return data.ice_servers
}
