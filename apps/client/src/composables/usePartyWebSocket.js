/**
 * Party WebSocket composable.
 *
 * Handles real-time synchronization for parties including
 * playback state, member updates, and automatic subscription management.
 */

import { inject, onUnmounted, provide, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useWebSocket } from './useWebSocket'
import { usePartyStore } from 'stores/party'
import { useAuthStore } from 'stores/auth'
import { logger } from 'src/utils/logger'

const partyConnection = Symbol('partyConnection')
const gameHint = Symbol('partyGameHint')

// Use the detail page's already authorized data as the picker suggestion.
export function usePartyGameHint(current) {
  const hint = inject(gameHint, null)
  if (hint && current) {
    hint.value = current
    onUnmounted(() => {
      if (hint.value === current) hint.value = null
    })
  }
  return () => hint?.value?.() ?? null
}

// A group can start without a title. Keep its one subscription across the library and player.
export function providePartyConnection() {
  const party = usePartyWebSocket()
  party.initialize()
  provide(partyConnection, party)
  provide(gameHint, shallowRef(null))
}

export function usePartyConnection() {
  return inject(partyConnection)
}

export function usePartyWebSocket() {
  const ws = useWebSocket()
  const partyStore = usePartyStore()
  const authStore = useAuthStore()
  const router = useRouter()
  let isSubscribed = false
  let onSyncRequestedCallback = null

  /**
   * Handle party sync events from other members.
   */
  function handlePartySync(event, data) {
    logger.debug('[Party] Received sync:', data)

    // Don't apply sync from ourselves
    const currentUserId = authStore.user?.guid
    if (data.from_user_id === currentUserId) {
      return
    }

    // Update sync state in store
    partyStore.updateSyncState({
      current_time: data.current_time,
      is_playing: data.is_playing,
      playback_rate: data.playback_rate || 1.0,
    })
  }

  /**
   * Handle party member update events.
   */
  function handlePartyMemberUpdate(event, data) {
    logger.debug('[Party] Member update:', data)

    if (data.user_id) {
      partyStore.updateMemberStatus(data.user_id, {
        last_position: data.last_position,
        is_connected: data.is_connected,
        last_heartbeat: new Date(),
      })
    }
  }

  /**
   * Handle sync request from a late joiner — only the host responds.
   */
  function handlePartySyncRequested(event, data) {
    logger.debug('[Party] Sync requested:', data)

    // Only the host responds to avoid duplicate syncs
    if (!partyStore.isHost) return

    const currentUserId = authStore.user?.guid
    if (data.requesting_user_id === currentUserId) return

    if (onSyncRequestedCallback) {
      onSyncRequestedCallback()
    }
  }

  /**
   * Handle media change events — navigate participants to the new content.
   */
  function handlePartyMediaChanged(event, data) {
    logger.debug('[Party] Media changed:', data)

    const currentUserId = authStore.user?.guid
    if (!partyStore.activeParty || !data.media_id || !data.media_type) return
    if (data.media_type === 'game') {
      // Only a fresh, authorized response can identify the game to watch.
      void partyStore.fetchPartyDetails()
      return
    }
    Object.assign(partyStore.activeParty, {
      media_id: data.media_id,
      media_type: data.media_type,
      media_title: data.media_title,
      current_time: 0,
      adjusted_current_time: 0,
      is_playing: false,
    })
    if (data.from_user_id !== currentUserId) {
      logger.info('[Party] Navigating to new media:', data.media_id)
      router.push(`/play/${data.media_id}?type=${data.media_type}`)
    }
  }

  /**
   * Handle party member kicked events.
   */
  function handlePartyMemberKicked(event, data) {
    logger.debug('[Party] Member kicked:', data)

    const currentUserId = authStore.user?.guid

    if (data.kicked_user_id === currentUserId) {
      // We were kicked - reset state
      partyStore.resetState()
    } else {
      // Someone else was kicked - remove from member list
      partyStore.removeMember(data.kicked_user_id)
    }
  }

  // Stored so subscribe and unsubscribe pass the same function reference;
  // otherwise the WS layer can't find the listener to remove.
  let partyEventHandler = null

  /**
   * Subscribe to party events.
   */
  function subscribe(partyId) {
    if (!partyId || isSubscribed) return

    logger.debug('[Party] Subscribing to party:', partyId)

    partyEventHandler = (event, data) => {
      if (data?.party_id !== partyStore.activeParty?.guid) return
      if (event === 'party_access_lost') {
        partyStore.resetState()
      } else if (event === 'party_roster_changed') {
        void partyStore.fetchPartyDetails()
      } else if (event === 'party_sync') {
        handlePartySync(event, data)
      } else if (event === 'party_member_update') {
        handlePartyMemberUpdate(event, data)
      } else if (event === 'party_member_kicked') {
        handlePartyMemberKicked(event, data)
      } else if (event === 'party_sync_requested') {
        handlePartySyncRequested(event, data)
      } else if (event === 'party_media_changed') {
        handlePartyMediaChanged(event, data)
      }
    }

    ws.subscribe('party', partyId, partyEventHandler)

    isSubscribed = true
    partyStore.isConnected = true
  }

  /**
   * Unsubscribe from party events.
   */
  function unsubscribe(partyId) {
    if (!partyId || !isSubscribed) return

    logger.debug('[Party] Unsubscribing from party:', partyId)

    if (partyEventHandler) {
      ws.unsubscribe('party', partyId, partyEventHandler)
      partyEventHandler = null
    }

    isSubscribed = false
    partyStore.isConnected = false
  }

  /**
   * Send playback sync to all party members.
   */
  function syncPlayback(currentTime, isPlaying, playbackRate = 1.0) {
    if (!partyStore.activeParty?.guid) {
      logger.warn('[Party] Cannot sync: no active party')
      return false
    }

    return ws.sendWatchPartySync(partyStore.activeParty.guid, currentTime, isPlaying, playbackRate)
  }

  /**
   * Request sync from the host (used by late joiners).
   */
  function requestSync() {
    if (!partyStore.activeParty?.guid) {
      logger.warn('[Party] Cannot request sync: no active party')
      return false
    }

    return ws.send({
      action: 'party_request_sync',
      party_id: partyStore.activeParty.guid,
    })
  }

  /**
   * Register callback for when a sync is requested (host responds with current state).
   */
  function onSyncRequested(callback) {
    onSyncRequestedCallback = callback
  }

  /**
   * Send member update (position/status).
   */
  function updateMemberStatus(lastPosition, isConnected = true) {
    if (!partyStore.activeParty?.guid) {
      return false
    }

    return ws.sendWatchPartyMemberUpdate(partyStore.activeParty.guid, lastPosition, isConnected)
  }

  /**
   * After a WS reconnect, resubscribeAll() in useWebSocket re-sends the
   * subscribe frame, but the host may have sent a sync while we were gone.
   * Ask the host for the current state so our timeline snaps back.
   */
  function handleReconnect() {
    if (partyStore.activeParty?.guid && isSubscribed) {
      logger.debug('[Party] Reconnected — re-requesting host sync')
      void partyStore.fetchPartyDetails()
      if (partyStore.activeParty.media_type !== 'game') requestSync()
      updateMemberStatus(partyStore.syncState?.currentTime ?? 0, true)
    }
  }

  let stopReconnectListener = null

  /**
   * Initialize party WebSocket integration.
   * Automatically subscribes/unsubscribes based on active party.
   */
  function initialize() {
    watch(
      () => authStore.user?.guid,
      (id, previous) => {
        if (previous && previous !== id) partyStore.resetState()
      },
    )
    // The Join action handles entering an already running game. Follow only
    // transitions in the room we were in, including ones missed while offline.
    watch(
      [() => partyStore.activeParty?.guid, () => partyStore.activeParty?.game_session_id],
      ([room, session], [previousRoom, previousSession]) => {
        if (!room || previousRoom !== room || !session || session === previousSession) return
        const current = partyStore.activeParty
        if (!current.game_host_id || current.game_host_id === authStore.user?.guid) return
        const target = partyStore.gameTarget()
        if (!target || router.currentRoute?.value?.query?.session === session) return
        void router.push(target)
      },
    )
    // Auto-subscribe when party becomes active
    watch(
      () => partyStore.activeParty?.guid,
      (newPartyId, oldPartyId) => {
        if (oldPartyId && oldPartyId !== newPartyId) {
          unsubscribe(oldPartyId)
        }

        if (newPartyId) {
          subscribe(newPartyId)
        } else {
          partyStore.stopHeartbeat()
        }
      },
      { immediate: true },
    )

    watch(
      [() => partyStore.activeParty?.guid, () => partyStore.activeParty?.media_type],
      ([id]) => {
        if (id) partyStore.startHeartbeat()
      },
      { immediate: true },
    )
    stopReconnectListener = ws.onReconnected(handleReconnect)
  }

  // Cleanup on unmount
  onUnmounted(() => {
    if (partyStore.activeParty?.guid) {
      unsubscribe(partyStore.activeParty.guid)
    }
    partyStore.stopHeartbeat()
    if (stopReconnectListener) {
      stopReconnectListener()
      stopReconnectListener = null
    }
  })

  return {
    // State
    isConnected: ws.isConnected,
    connectionState: ws.connectionState,

    // Methods
    subscribe,
    unsubscribe,
    syncPlayback,
    requestSync,
    onSyncRequested,
    updateMemberStatus,
    initialize,
  }
}
