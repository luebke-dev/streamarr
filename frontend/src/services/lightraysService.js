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

export async function listAdminGames() {
  const { data } = await api.get('/api/lightrays/admin/sessions')
  return data
}

export async function gameContainerStats(sessionId) {
  const { data } = await api.get('/api/lightrays/stats/' + encodeURIComponent(sessionId), {
    timeout: 3000,
  })
  return data
}

export async function gameGpuPercent(sessionId) {
  const data = await gameContainerStats(sessionId)
  return Number.isFinite(data?.gpu_percent) ? data.gpu_percent : null
}

export async function gamePreflight(mediaId) {
  const { data } = await api.post('/api/lightrays/preflight/' + encodeURIComponent(mediaId), null, {
    timeout: 3500,
  })
  return data.ice_servers
}

const twitch = '/api/lightrays/twitch'

export async function twitchAccount() {
  try {
    return (await api.get(twitch + '/account')).data
  } catch (error) {
    if (error.response?.status !== 404) throw error
    return (await api.get(twitch)).data
  }
}
export const twitchChannel = async () => (await api.get(twitch + '/channel')).data
export const twitchConnect = async () => (await api.post(twitch + '/connect')).data
export const twitchActivate = async (flow) => (await api.post(twitch + '/activate', { flow })).data
export const twitchApp = (client_id) => api.put(twitch + '/app', { client_id })
export const twitchAutomation = (automatic, tags) =>
  api.put(twitch + '/automation', { automatic, tags })

export async function setTwitchKey(key) {
  const response = key ? await api.put(twitch, { key }) : await api.delete(twitch)
  return response.data.configured
}

export async function twitchCommand(sessionId, action) {
  const result = (
    await api.post(twitch + '/' + encodeURIComponent(sessionId) + '/' + action, null, {
      timeout: 7500,
    })
  ).data
  return ['status', 'facecam', 'mic'].includes(action) ? result : result.status
}
