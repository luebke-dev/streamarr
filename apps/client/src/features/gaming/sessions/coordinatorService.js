import { api } from 'src/shared/api/client'
import { approvalParams, bindApproval } from 'src/features/playback/approval'

// Coordinator game-streaming API. Kept in the services layer so components and
// composables don't import the HTTP client directly (see eslint.config.js — the
// data layer is the one place allowed to talk to axios).

export async function resetGameMods(game) {
  await api.post('/api/coordinator/installations/games/' + encodeURIComponent(game) + '/reset-mods')
}

/**
 * Launch a game-streaming session for a media item.
 * @returns the response payload (session_id, ws_ticket, websocket_url, ice_servers, …)
 */
export async function launchGameSession(
  mediaGuid,
  {
    width,
    height,
    fps = 60,
    bitrateKbps = 10000,
    platform = null,
    partyId = null,
    controllers = 1,
    couch = null,
  } = {},
) {
  const grant = approvalParams(mediaGuid)
  const response = await api.post(`/api/coordinator/launch/${mediaGuid}`, {
    ...grant,
    width,
    height,
    fps,
    bitrate_kbps: bitrateKbps,
    platform,
    ...(partyId ? { party_id: partyId } : {}),
    ...(controllers > 1 ? { controllers } : {}),
    ...(couch ? { couch } : {}),
  })
  bindApproval(mediaGuid, response.data, grant.access_request)
  return response.data
}

// Codes, guest tickets and invitation IDs never go in URLs or local storage.
export async function couchScreen(operation, data) {
  const response = await api.post('/api/coordinator/couch/' + operation, data, {
    timeout: operation === 'approve' ? 60000 : 6000,
  })
  return response.data
}

/**
 * List the platforms a game can be played on (N64, PC, …) with per-platform
 * download/availability status, for the player's version picker.
 */
export async function getGamePlatforms(mediaGuid) {
  const params = approvalParams(mediaGuid)
  const response = await api.get(
    `/api/coordinator/platforms/${mediaGuid}`,
    ...(params.access_request ? [{ params }] : []),
  )
  return response.data
}

export function selectGameRom(mediaGuid, fileGuid) {
  return api.put(`/api/coordinator/platforms/${mediaGuid}/rom`, { file_guid: fileGuid })
}

/** Stop a running game-streaming session. */
export function stopGameSession(sessionId) {
  return api.post('/api/coordinator/stop', { session_id: sessionId })
}

export async function renewGameTicket(sessionId) {
  const response = await api.post(
    '/api/coordinator/reconnect',
    { session_id: sessionId },
    { timeout: 3500 },
  )
  return response.data
}

export async function attachGameSession(mediaId, { session_id, mode, width, height, resume }) {
  if (!['join', 'takeover'].includes(mode)) throw new Error('Invalid session action')
  return (
    await api.post('/api/coordinator/reconnect', {
      session_id,
      mode,
      ...(resume ? { resume: true } : {}),
      media_id: mediaId,
      width,
      height,
    })
  ).data
}

export async function gameContainerStats(sessionId) {
  const { data } = await api.get('/api/coordinator/stats/' + encodeURIComponent(sessionId), {
    timeout: 3000,
  })
  return data
}

export async function gameGpuPercent(sessionId) {
  const data = await gameContainerStats(sessionId)
  return Number.isFinite(data?.gpu_percent) ? data.gpu_percent : null
}

export async function gamePreflight(mediaId) {
  const { data } = await api.post(
    '/api/coordinator/preflight/' + encodeURIComponent(mediaId),
    null,
    {
      ...(approvalParams(mediaId).access_request ? { params: approvalParams(mediaId) } : {}),
      timeout: 3500,
    },
  )
  return data.ice_servers
}

const twitch = '/api/coordinator/twitch'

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

export async function twitchCommand(sessionId, action, payload = null) {
  const result = (
    await api.post(twitch + '/' + encodeURIComponent(sessionId) + '/' + action, payload, {
      timeout: 7500,
    })
  ).data
  return ['status', 'facecam', 'mic'].includes(action) ? result : result.status
}

export async function gameSaveAction(mediaGuid, data) {
  const response = await api.post('/api/coordinator/saves/' + encodeURIComponent(mediaGuid), data, {
    timeout: 180000,
  })
  return response.data
}
