import { computed, ref, watch } from 'vue'
import { Notify } from 'quasar'

// A party is only a way to discover / authorize the shared session. Launch
// and reconnect stay on the same transport as a player's private stream.
export function useGameParty({ store, auth, uuid, contentInfo, route, t }) {
  const shareGame = ref(false)
  const controller = ref(0)
  const canShareGame = computed(() => {
    const room = store.activeParty
    return (
      !contentInfo.value?.extra_data?.launcher &&
      (!room ||
        (store.isHost &&
          !room.game_session_id &&
          (!room.media_id || (room.media_type === 'game' && room.media_id === uuid.value))))
    )
  })
  // The ticket establishes the role. Only the player's number can change on a
  // roster refresh, not whether they have the host's controls.
  watch(
    () => store.activeParty,
    (room) => {
      if (
        controller.value < 2 ||
        !room?.game_session_id ||
        room.game_session_id !== route.query.session
      )
        return
      const slot = room.members?.find(
        (m) => m.user_id === auth.user?.guid && m.is_connected,
      )?.controller
      if ([2, 3, 4].includes(slot)) controller.value = slot
    },
  )
  let created
  watch(uuid, () => {
    shareGame.value = false
    controller.value = 0
    created = null
  })
  async function prepare(target) {
    controller.value = 0
    if (target) {
      // Restore existing membership after a reload. Never silently join a
      // new group, or turn a failed attachment into a private launch.
      if (route.query.party) {
        const party = await store.restoreParty(route.query.party)
        if (
          !party ||
          party.media_id !== uuid.value ||
          party.game_session_id !== target.session_id
        ) {
          throw new Error(t('watchParty.unavailable'))
        }
      }
      return null
    }
    if (!shareGame.value) return null
    if (!canShareGame.value) throw new Error(t('watchParty.unavailable'))
    if (store.activeParty) return store.activeParty.guid
    const party = await store.createParty(uuid.value, 'game')
    created = party.guid
    return created
  }
  async function discardEmptyRoom() {
    if (!created || store.activeParty?.guid !== created) return
    const id = created
    created = null
    // A start may have succeeded even if its HTTP response was lost.
    const room = await store.fetchPartyDetails()
    if (room?.guid === id && !room.game_session_id) await store.endParty()
  }
  function started(result, roomId) {
    if (result.controller) controller.value = result.controller
    if (!roomId) {
      // Rejoining as host uses the owner's existing WebRTC ticket.
      const session = result.session_id ?? result.sessionId
      if (
        session &&
        !result.controller &&
        store.isHost &&
        store.activeParty?.game_session_id === session
      ) {
        controller.value = 1
      }
      return
    }
    if (!(result.party_shared ?? result.partyShared)) {
      Notify.create({ type: 'warning', message: t('watchParty.privateStart') })
      void discardEmptyRoom()
      return
    }
    created = null
    controller.value = 1
    if (store.activeParty?.guid === roomId) void store.fetchPartyDetails()
  }
  return { shareGame, canShareGame, controller, prepare, started, discardEmptyRoom }
}
