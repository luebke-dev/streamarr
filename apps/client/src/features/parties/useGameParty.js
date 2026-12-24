import { computed, ref, watch } from 'vue'
import { Notify } from 'quasar'

// A party is only a way to discover / authorize the shared session. Launch
// and reconnect stay on the same transport as a player's private stream.
export function useGameParty({ store, auth, uuid, contentInfo, route, t }) {
  const controller = ref(0)
  const localPads = ref(null)
  const guest = ref(false)
  const connected = ref(null)
  const canShareGame = computed(() => {
    const room = store.activeParty
    return Boolean(
      !contentInfo.value?.extra_data?.launcher &&
      (store.isHost || room?.allow_control) &&
      room?.guid &&
      !room.game_session_id,
    )
  })
  // Authority comes from the signed ticket. A spectator who takes P1 never
  // gains access to the owner's account, keyboard or broadcast controls.
  watch(
    () => store.activeParty,
    (room) => {
      if (
        !connected.value ||
        room?.game_session_id !== connected.value ||
        room.controllers_available == null
      )
        return
      const member = room.members?.find((m) => m.user_id === auth.user?.guid && m.is_connected)
      if (member)
        controller.value = [1, 2, 3, 4].includes(member.controller) ? member.controller : 0
    },
  )
  let intent
  watch(uuid, () => {
    intent = null
    connected.value = null
    guest.value = false
    controller.value = 0
    localPads.value = null
  })
  async function prepare(target) {
    controller.value = 0
    if (target) {
      // Re-create the local input layout when resuming from the library.
      // Only the Coordinator can authorize a phone for these slots.
      localPads.value =
        !route.query.party && ['2', '3', '4'].includes(route.query.pads)
          ? Number(route.query.pads)
          : null
      // Restore existing membership after a reload. Never silently join a
      // new group, or turn a failed attachment into a private launch.
      if (route.query.party) {
        const party = await store.restoreParty(route.query.party)
        if (
          !party ||
          party.media_id !== uuid.value ||
          party.game_session_id !== target.session_id
        ) {
          throw new Error(t('party.unavailable'))
        }
      }
      return null
    }
    if (!route.query.lobby) {
      // Ordinary launches follow the party's playback control. Device commands
      // and launchers never implicitly share an account or a login screen.
      if (route.query.play_command || !canShareGame.value) return null
      return store.activeParty.guid
    }
    intent ??= store.takeGameLaunch(route.query.lobby, uuid.value)
    if (!intent || contentInfo.value?.extra_data?.launcher) throw new Error(t('party.noLaunch'))
    if (intent.pads) {
      localPads.value = intent.pads
      return null
    }
    if (!canShareGame.value || store.activeParty.guid !== intent.room)
      throw new Error(t('party.noLaunch'))
    return intent.room
  }
  function started(result, roomId) {
    connected.value = result.session_id ?? result.sessionId ?? route.query.session
    guest.value = result.controller != null
    controller.value = result.controller ?? 0
    if (!roomId) {
      // Rejoining as host uses the owner's existing WebRTC ticket.
      const session = result.session_id ?? result.sessionId
      if (
        session &&
        !guest.value &&
        (store.activeParty?.game_host_id
          ? store.activeParty.game_host_id === auth.user?.guid
          : store.isHost) &&
        store.activeParty?.game_session_id === session
      ) {
        controller.value = 1
      }
      return
    }
    if (!(result.party_shared ?? result.partyShared)) {
      Notify.create({ type: 'warning', message: t('party.privateStart') })
      return
    }
    intent = null
    controller.value = 1
    if (store.activeParty?.guid === roomId) void store.fetchPartyDetails()
  }
  return { localPads, controller, guest, prepare, started }
}
