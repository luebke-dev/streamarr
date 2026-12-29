/**
 * WebSocket composable for real-time updates.
 *
 * Provides a persistent WebSocket connection to the backend with
 * automatic reconnection and subscription management.
 */

import { ref, computed } from 'vue'
import { getAccessToken, getServerUrl } from 'src/platform/authStorage'
import {
  generateDeviceId,
  getDeviceInfo,
  getStoredDeviceId,
} from 'src/shared/session/deviceIdentity'
import { logger } from 'src/shared/utils/logger'

// Connection states
const ConnectionState = {
  DISCONNECTED: 'disconnected',
  CONNECTING: 'connecting',
  CONNECTED: 'connected',
  RECONNECTING: 'reconnecting',
}

// Singleton WebSocket instance for the app
let globalSocket = null
let globalState = ref(ConnectionState.DISCONNECTED)
let reconnectAttempts = 0
let reconnectTimeout = null
let heartbeatInterval = null
let responseDeadline = null
let recoverSession = null
let sessionGeneration = 0
let statusTimer = null
let lastStatus = null
// Tabs share the device ID. Keep the player ID in memory through socket
// reconnects so the first pause after a restart still belongs to this tab.
let playbackInstance = null
// True while we're parked waiting for a network/visibility event to resume
// after exhausting the reconnect budget — prevents stacking listeners.
let resumeListenersRegistered = false
// Holds the exact listener refs so we can detach them again.
let resumeHandlers = null
const MAX_RECONNECT_ATTEMPTS = 10
const RECONNECT_DELAY_BASE = 1000 // Start with 1 second
const HEARTBEAT_INTERVAL = 30000 // 30 seconds
const STATUS_UPDATE_INTERVAL = 5000 // 5 seconds

// Event handlers by channel
const eventHandlers = new Map()

// Global event handlers (for all events regardless of channel)
const globalEventHandlers = new Map()

// Lifecycle listeners fired *after* a reconnect re-opens the socket. Lets
// components refetch their REST state so events that dropped during the gap
// are reconciled without a custom replay protocol.
const reconnectListeners = new Set()

// True once we've been connected at least once this session — used to
// distinguish "first connect" (no refetch needed) from "reconnect".
let hasEverConnected = false

// Current playback state (updated by PlayPage)
const emptyPlayback = () => ({
  isPlaying: false,
  mediaType: null,
  mediaGuid: null,
  mediaTitle: null,
  position: 0,
  duration: 0,
})
const currentPlayback = ref(emptyPlayback())

/**
 * Get the WebSocket URL from the stored server URL (same source as axios baseURL).
 */
function getWebSocketUrl() {
  const deviceId = getStoredDeviceId()

  // Derive host + protocol from the stored server URL (set on the login page),
  // falling back to the current page origin for same-origin / dev-proxy setups.
  const serverUrl = getServerUrl()
  let protocol, host
  if (serverUrl) {
    try {
      const parsed = new URL(serverUrl)
      protocol = parsed.protocol === 'https:' ? 'wss:' : 'ws:'
      host = parsed.host
    } catch (e) {
      // Invalid serverUrl; fall back to current window location for WS
      logger.warn('Invalid WS server URL, falling back to window.location', e)
      protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      host = window.location.host
    }
  } else {
    protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    host = window.location.host
  }

  const url = new URL('/api/ws', `${protocol}//${host}`)
  if (deviceId) url.searchParams.set('device_id', deviceId)
  return url.href
}

/** Connect the authenticated session once. */
function connect(options) {
  if (options?.recoverSession) recoverSession = options.recoverSession
  if (globalSocket?.readyState === WebSocket.OPEN) {
    return
  }

  if (globalSocket?.readyState === WebSocket.CONNECTING) {
    return
  }

  const token = getAccessToken()
  if (!token) {
    logger.warn('[WebSocket] No auth token available')
    return
  }

  clearTimeout(reconnectTimeout)
  reconnectTimeout = null
  globalState.value = ConnectionState.CONNECTING
  const wsUrl = getWebSocketUrl()

  logger.debug('[WebSocket] Connecting')

  try {
    const socket = new WebSocket(wsUrl, ['streamarr.v1', `auth.${token}`])
    globalSocket = socket
    let opened = false
    expectResponse(socket)

    socket.onopen = () => {
      if (socket !== globalSocket) return
      logger.debug('[WebSocket] Connected')
      opened = true
      const wasReconnect = hasEverConnected
      globalState.value = ConnectionState.CONNECTED
      reconnectAttempts = 0
      hasEverConnected = true
      removeResumeListeners()

      startHeartbeat()
      if (wasReconnect && currentPlayback.value.mediaGuid) sendDeviceStatus()
      else scheduleStatusRefresh()
      resubscribeAll()

      // Second and later connects: fire lifecycle listeners so components
      // can re-fetch their current state (party-sync position, availability,
      // files list, etc.). Events that landed during the disconnect gap are
      // not replayed; the refetch is the reconciliation.
      if (wasReconnect) {
        logger.debug('[WebSocket] Reconnected — firing %d listener(s)', reconnectListeners.size)
        notifyHandlers(reconnectListeners)
      }
    }

    socket.onclose = async (event) => {
      if (socket !== globalSocket) return
      globalSocket = null
      logger.debug('[WebSocket] Closed:', event.code, event.reason)
      globalState.value = ConnectionState.DISCONNECTED
      stopHeartbeat()
      stopStatusRefresh()

      // A rejected HTTP upgrade often appears as 1006 in browsers.
      // Let the same authenticated HTTP client distinguish expiry from an outage.
      const denied = event.code === 4003
      const expired = event.code === 4001
      const handshakeFailed = !opened && event.code === 1006 && reconnectAttempts % 3 === 0
      if (recoverSession && (denied || expired || handshakeFailed)) {
        const generation = sessionGeneration
        try {
          await recoverSession(event.code)
        } catch (error) {
          logger.debug('[WebSocket] Session check failed', error.response?.status)
        }
        if (generation !== sessionGeneration || globalSocket || !getAccessToken()) return
      }
      // Explicit disconnect detaches the socket before close, including logout.
      if (!denied && (!expired || recoverSession)) scheduleReconnect()
    }

    socket.onerror = (error) => {
      if (socket !== globalSocket) return
      logger.warn('[WebSocket] Transport error', error.type)
    }

    socket.onmessage = (event) => {
      if (socket !== globalSocket) return
      try {
        const message = JSON.parse(event.data)
        clearTimeout(responseDeadline)
        handleMessage(message)
      } catch (e) {
        logger.error('[WebSocket] Failed to parse message:', e)
      }
    }
  } catch (error) {
    logger.error('[WebSocket] Failed to create connection:', error)
    globalState.value = ConnectionState.DISCONNECTED
    scheduleReconnect()
  }
}

/**
 * Disconnect from the WebSocket server.
 */
function disconnect({ clearHandlers = true } = {}) {
  sessionGeneration++
  if (reconnectTimeout) {
    clearTimeout(reconnectTimeout)
    reconnectTimeout = null
  }

  stopHeartbeat()
  stopStatusRefresh()
  removeResumeListeners()

  if (globalSocket) {
    const socket = globalSocket
    globalSocket = null
    socket.close(1000, 'Client disconnect')
  }

  if (clearHandlers) {
    // Clear all event handlers to prevent memory leaks
    eventHandlers.clear()
    globalEventHandlers.clear()
    reconnectListeners.clear()
    hasEverConnected = false
    recoverSession = null
    currentPlayback.value = emptyPlayback()
    playbackInstance = null
  }

  globalState.value = ConnectionState.DISCONNECTED
  reconnectAttempts = 0
}

/**
 * Register a callback fired after a successful reconnect. Use this from
 * components that need to refetch REST state once the socket is back up —
 * events missed during the disconnect gap are not replayed. Returns an
 * unsubscribe function; caller is responsible for calling it on unmount.
 */
function onReconnected(handler) {
  reconnectListeners.add(handler)
  return () => reconnectListeners.delete(handler)
}

function offReconnected(handler) {
  reconnectListeners.delete(handler)
}

/**
 * Schedule a reconnection attempt.
 */
function scheduleReconnect() {
  if (reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
    logger.error(
      '[WebSocket] Max reconnect attempts reached — parking until network/visibility resumes',
    )
    registerResumeListeners()
    return
  }

  globalState.value = ConnectionState.RECONNECTING
  reconnectAttempts++

  // Exponential backoff with jitter
  const delay =
    Math.min(RECONNECT_DELAY_BASE * Math.pow(2, reconnectAttempts - 1), 30000) +
    Math.random() * 1000

  logger.debug(`[WebSocket] Reconnecting in ${Math.round(delay)}ms (attempt ${reconnectAttempts})`)

  clearTimeout(reconnectTimeout)
  reconnectTimeout = setTimeout(() => {
    connect()
  }, delay)
}

/**
 * Once the reconnect budget is exhausted we stop the exponential-backoff
 * loop, but we must not stay dead forever: a laptop that slept or lost wifi
 * for a few minutes should recover on wake. Register one-shot listeners that
 * reset the attempt counter and reconnect when the browser signals the
 * network is back (`online`) or the tab becomes visible/focused again.
 */
function registerResumeListeners() {
  if (resumeListenersRegistered || typeof window === 'undefined') {
    return
  }
  resumeListenersRegistered = true

  const resume = () => {
    // Only resume if we're still meant to be connected (have a token) and
    // aren't already re-establishing.
    if (
      globalSocket?.readyState === WebSocket.OPEN ||
      globalSocket?.readyState === WebSocket.CONNECTING
    ) {
      removeResumeListeners()
      return
    }
    if (!getAccessToken()) {
      return
    }
    logger.debug('[WebSocket] Resume signal received — retrying connection')
    removeResumeListeners()
    reconnectAttempts = 0
    connect()
  }

  const onVisibility = () => {
    if (document.visibilityState === 'visible') {
      resume()
    }
  }

  // Stash the handlers so removeResumeListeners can detach the exact refs.
  resumeHandlers = { resume, onVisibility }
  window.addEventListener('online', resume)
  window.addEventListener('focus', resume)
  document.addEventListener('visibilitychange', onVisibility)
}

function removeResumeListeners() {
  if (!resumeListenersRegistered || typeof window === 'undefined') {
    return
  }
  resumeListenersRegistered = false
  if (resumeHandlers) {
    window.removeEventListener('online', resumeHandlers.resume)
    window.removeEventListener('focus', resumeHandlers.resume)
    document.removeEventListener('visibilitychange', resumeHandlers.onVisibility)
    resumeHandlers = null
  }
}

/**
 * Send current device/playback status to the server.
 */
function sendDeviceStatus(queue, force = true) {
  if (globalSocket?.readyState !== WebSocket.OPEN) return false
  const playing = currentPlayback.value
  playbackInstance ??= generateDeviceId()
  const payload = {
    device_id: getStoredDeviceId(),
    playback_instance: playbackInstance,
    is_playing: playing.isPlaying,
    media_type: playing.mediaType,
    media_guid: playing.mediaGuid,
    ...(playing.mediaSourceId ? { media_source_id: playing.mediaSourceId } : {}),
    media_title: playing.mediaTitle,
    position: Math.floor(playing.position),
    duration: Math.floor(playing.duration),
    volume: playing.volume,
  }
  // The server locks a device row per report. Keep full precision locally,
  // but send only changes visible on the wire and explicit queue updates.
  const signature = JSON.stringify(payload)
  if (!force && !queue && signature === lastStatus) return false
  const { platform, app_version, browser } = getDeviceInfo()
  const sent = send({
    client_info: { platform, app_version, browser },
    action: 'device_status',
    ...payload,
    ...(queue ? { music_queue: queue } : {}),
  })
  if (sent) {
    lastStatus = signature
    scheduleStatusRefresh()
  }
  return sent
}

function updatePlaybackStatus(status) {
  currentPlayback.value = {
    isPlaying: status.isPlaying ?? false,
    mediaType: status.mediaType ?? null,
    mediaGuid: status.mediaGuid ?? null,
    mediaSourceId: status.mediaSourceId ?? null,
    mediaTitle: status.mediaTitle ?? null,
    position: status.position ?? 0,
    duration: status.duration ?? 0,
    volume: status.volume,
  }
  sendDeviceStatus(status.queue, false)
}

function clearPlaybackStatus() {
  updatePlaybackStatus({})
}

// A playback change already refreshes presence. Only send another report
// when five seconds pass without one, including during pause and idle.
function scheduleStatusRefresh() {
  clearTimeout(statusTimer)
  statusTimer = setTimeout(() => sendDeviceStatus(), STATUS_UPDATE_INTERVAL)
}

function stopStatusRefresh() {
  clearTimeout(statusTimer)
  statusTimer = null
  lastStatus = null
}

/**
 * Register a handler for a specific event type (global, not channel-scoped).
 * Returns an unsubscribe function.
 */
function on(eventType, handler) {
  onGlobalEvent(eventType, handler)
  return () => off(eventType, handler)
}

/**
 * Remove a previously registered global event handler.
 */
function off(eventType, handler) {
  offGlobalEvent(eventType, handler)
}

// Detect both a stalled handshake and a half-open connection after a network change.
function expectResponse(socket) {
  clearTimeout(responseDeadline)
  responseDeadline = setTimeout(() => {
    if (socket !== globalSocket) return
    globalSocket = null
    stopHeartbeat()
    stopStatusRefresh()
    socket.close(4000, 'Response timeout')
    scheduleReconnect()
  }, 15000)
}

function startHeartbeat() {
  stopHeartbeat()
  heartbeatInterval = setInterval(() => {
    if (globalSocket?.readyState === WebSocket.OPEN) {
      expectResponse(globalSocket)
      send({ action: 'ping' })
    }
  }, HEARTBEAT_INTERVAL)
}

/**
 * Stop the heartbeat interval.
 */
function stopHeartbeat() {
  clearTimeout(responseDeadline)
  if (heartbeatInterval) {
    clearInterval(heartbeatInterval)
    heartbeatInterval = null
  }
}

/**
 * Send a message to the server.
 */
function send(message) {
  if (globalSocket?.readyState === WebSocket.OPEN) {
    globalSocket.send(JSON.stringify(message))
    return true
  }
  logger.warn('[WebSocket] Cannot send, not connected')
  return false
}

const mediaEvents = new Set([
  'metadata_updated',
  'releases_updated',
  'files_updated',
  'media_available',
  'children_updated',
  'download_updated',
])
const partyEvents = new Set([
  'party_sync',
  'party_member_update',
  'party_member_kicked',
  'party_access_lost',
  'party_sync_requested',
  'party_media_changed',
  'party_roster_changed',
])

function eventChannel(event, data) {
  if (partyEvents.has(event) && data?.party_id) return `party:${data.party_id}`
  if (!mediaEvents.has(event)) return null
  if (data?.media_item_id) return `media_item:${data.media_item_id}`
  if (data?.episode_id) return `episode:${data.episode_id}`
  if (data?.movie_id) return `movie:${data.movie_id}`
  return null
}

function notifyHandlers(handlers, ...args) {
  if (!handlers) return
  const report = (error) => logger.error('[WebSocket] Handler error:', error)
  // A handler may replace its subscription while processing this event.
  for (const handler of [...handlers]) {
    try {
      const result = handler(...args)
      if (result?.catch) result.catch(report)
    } catch (error) {
      report(error)
    }
  }
}

function handleMessage({ event, data }) {
  logger.debug('[WebSocket] Received:', event)
  notifyHandlers(globalEventHandlers.get(event), data)
  const channel = eventChannel(event, data)
  if (channel) notifyHandlers(eventHandlers.get(channel), event, data)
}

/**
 * Re-subscribe to all channels after reconnection.
 */
function resubscribeAll() {
  for (const channelKey of eventHandlers.keys()) {
    const [resourceType, resourceId] = channelKey.split(':')
    send({
      action: 'subscribe',
      resource_type: resourceType,
      resource_id: resourceId,
    })
  }
}

/**
 * Subscribe to events for a specific resource.
 */
function subscribe(resourceType, resourceId, handler) {
  // Ensure we have a primitive value, not a Vue reactive object
  const resolvedId =
    typeof resourceId === 'object' && resourceId !== null && 'value' in resourceId
      ? resourceId.value
      : resourceId

  if (!resolvedId) {
    logger.warn('[WebSocket] Cannot subscribe: resourceId is empty')
    return
  }

  const channelKey = `${resourceType}:${resolvedId}`

  if (!eventHandlers.has(channelKey)) {
    eventHandlers.set(channelKey, new Set())

    // Send subscribe message if connected
    if (globalSocket?.readyState === WebSocket.OPEN) {
      send({
        action: 'subscribe',
        resource_type: resourceType,
        resource_id: String(resolvedId),
      })
    }
  }

  eventHandlers.get(channelKey).add(handler)

  logger.debug('[WebSocket] Subscribed to:', channelKey)
}

/**
 * Unsubscribe from events for a specific resource.
 */
function unsubscribe(resourceType, resourceId, handler) {
  // Ensure we have a primitive value, not a Vue reactive object
  const resolvedId =
    typeof resourceId === 'object' && resourceId !== null && 'value' in resourceId
      ? resourceId.value
      : resourceId

  if (!resolvedId) {
    return
  }

  const channelKey = `${resourceType}:${resolvedId}`

  const handlers = eventHandlers.get(channelKey)
  if (handlers) {
    handlers.delete(handler)

    if (handlers.size === 0) {
      eventHandlers.delete(channelKey)

      // Send unsubscribe message if connected
      if (globalSocket?.readyState === WebSocket.OPEN) {
        send({
          action: 'unsubscribe',
          resource_type: resourceType,
          resource_id: String(resolvedId),
        })
      }
    }
  }

  logger.debug('[WebSocket] Unsubscribed from:', channelKey)
}

/**
 * Add a global event handler for all events of a specific type.
 */
function onGlobalEvent(eventType, handler) {
  if (!globalEventHandlers.has(eventType)) {
    globalEventHandlers.set(eventType, new Set())
  }
  globalEventHandlers.get(eventType).add(handler)
}

/**
 * Remove a global event handler.
 */
function offGlobalEvent(eventType, handler) {
  const handlers = globalEventHandlers.get(eventType)
  if (handlers) {
    handlers.delete(handler)
    if (handlers.size === 0) {
      globalEventHandlers.delete(eventType)
    }
  }
}

/**
 * Send party playback sync event.
 */
function sendWatchPartySync(partyId, currentTime, isPlaying, playbackRate = 1.0) {
  return send({
    action: 'party_sync',
    party_id: partyId,
    current_time: currentTime,
    is_playing: isPlaying,
    playback_rate: playbackRate,
  })
}

/**
 * Send party member update event.
 */
function sendWatchPartyMemberUpdate(partyId, lastPosition, isConnected = true) {
  return send({
    action: 'party_member_update',
    party_id: partyId,
    last_position: lastPosition,
    is_connected: isConnected,
  })
}

/**
 * Vue composable for WebSocket functionality.
 */
export function useWebSocket() {
  const isConnected = computed(() => globalState.value === ConnectionState.CONNECTED)
  const connectionState = computed(() => globalState.value)

  return {
    // State
    isConnected,
    connectionState,
    ConnectionState,
    currentPlayback,

    // Methods
    connect,
    disconnect,
    send,
    subscribe,
    unsubscribe,
    on,
    off,
    onGlobalEvent,
    offGlobalEvent,
    onReconnected,
    offReconnected,
    sendDeviceStatus,
    updatePlaybackStatus,
    clearPlaybackStatus,
    sendWatchPartySync,
    sendWatchPartyMemberUpdate,
  }
}
