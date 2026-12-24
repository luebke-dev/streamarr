import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { api } from 'src/shared/api/client'
import { useAuthStore } from 'src/shared/session/auth'
import { logger } from 'src/shared/utils/logger'

export const usePartyStore = defineStore('party', () => {
  // State
  const activeParty = ref(null)
  const members = ref([])
  const isHost = ref(false)
  const isConnected = ref(false)
  const syncState = ref({
    currentTime: 0,
    isPlaying: false,
    playbackRate: 1.0,
    lastSyncAt: null,
  })

  // Computed
  const isInParty = computed(() => activeParty.value !== null)
  const partyCode = computed(() => activeParty.value?.party_code || null)
  const memberCount = computed(() => members.value.length)
  const connectedMembers = computed(() => members.value.filter((m) => m.is_connected))

  const controlsParty = computed(() => isHost.value || Boolean(activeParty.value?.allow_control))
  const controllerBusy = ref(false)

  // Keep the couch setup in this tab while the players browse the ordinary
  // library. No session starts until the last independent game is selected.
  const couchSelection = ref(null)
  const choosingGame = computed(() =>
    Boolean(
      couchSelection.value ||
      (controlsParty.value && activeParty.value?.guid && !activeParty.value.game_session_id),
    ),
  )

  function browseCouch({ count, seats, layout }) {
    if (isInParty.value || ![2, 3, 4].includes(count)) return false
    if (
      seats &&
      (seats.length !== count - 1 ||
        seats.some((seat) => !['guest', 'account'].includes(seat.kind)))
    )
      return false
    launch = null
    couchSelection.value = {
      count,
      layout,
      index: 0,
      screens: seats
        ? [{ kind: 'host' }, ...seats.map(({ kind, same }) => ({ kind, same }))]
        : null,
    }
    return true
  }

  function cancelCouch() {
    couchSelection.value = null
  }

  function selectGame(item) {
    if (!choosingGame.value || !item?.guid || item.launcher || item.extra_data?.launcher)
      return null
    const setup = couchSelection.value
    if (!setup) return planGame(item.guid)
    const { screens, index, count, layout } = setup
    if (!screens) {
      cancelCouch()
      return planGame(item.guid, { pads: count })
    }
    screens[index].game = { mediaId: item.guid, title: item.title }
    const next = screens.findIndex((slot) => !slot.same && !slot.game)
    if (next !== -1) {
      setup.index = next
      return { path: '/games' }
    }
    cancelCouch()
    return planScreens(
      screens.map((s) => ({
        kind: s.kind,
        ...(s.same ? screens[0].game : s.game),
      })),
      layout,
    )
  }

  // A party-ID in a URL is never sufficient to select a game or claim a pad.
  let launch
  function planGame(mediaId, { pads = null } = {}) {
    const room = activeParty.value?.guid
    if (
      pads
        ? isInParty.value || ![2, 3, 4].includes(pads)
        : !room || !controlsParty.value || activeParty.value.game_session_id
    )
      return null
    const id = crypto.randomUUID()
    launch = { id, mediaId, pads, room: pads ? null : room, until: Date.now() + 300000 }
    return { name: 'play', params: { id: mediaId }, query: { type: 'game', lobby: id } }
  }
  function takeGameLaunch(id, mediaId) {
    if (!launch || launch.id !== id || launch.mediaId !== mediaId || launch.until < Date.now())
      return null
    const selection = launch
    launch = null
    return selection
  }

  // Split play is local and can launch several sessions. Only a fresh
  // selection made in this tab is accepted, even when restoring history.
  function planScreens(screens, layout = 'auto') {
    if (
      isInParty.value ||
      !Array.isArray(screens) ||
      screens.length < 2 ||
      screens.length > 4 ||
      screens.some(
        (s, i) => !s.mediaId || !(i ? ['guest', 'account'].includes(s.kind) : s.kind === 'host'),
      )
    )
      return null
    const id = crypto.randomUUID()
    launch = { id, screens, layout, until: Date.now() + 60000 }
    return { name: 'couch-play', query: { lobby: id } }
  }
  function takeScreens(id) {
    if (!launch?.screens || launch.id !== id || launch.until < Date.now() || isInParty.value)
      return null
    const { screens, layout } = launch
    launch = null
    return { screens, layout }
  }

  // Actions
  function activate(party, host) {
    cancelCouch()
    launch = null
    activeParty.value = party
    members.value = party.members || []
    isHost.value = host
    return party
  }

  async function createParty(mediaId = null, mediaType = null, options = {}) {
    const payload = {
      name: options.name || null,
      allow_control: options.allowControl || false,
      ...(options.gameMode ? { game_mode: options.gameMode } : {}),
    }
    if (mediaId && mediaType) {
      payload.media_id = mediaId
      payload.media_type = mediaType
    }
    const { data } = await api.post('/api/parties', payload)
    return activate(data, true)
  }

  async function joinParty(invitation) {
    const { data } = await api.post('/api/parties/join', invitation)
    return activate(data, Boolean(data.owner_id && data.owner_id === useAuthStore().user?.guid))
  }

  async function restoreParty(id) {
    if (typeof id !== 'string' || !/^[0-9a-f-]{36}$/i.test(id)) return null
    if (activeParty.value?.guid === id) return fetchPartyDetails()
    if (isInParty.value) return null
    const { data } = await api.get(`/api/parties/${id}`)
    if (data.guid !== id || isInParty.value) return null
    return activate(data, data.owner_id === useAuthStore().user?.guid)
  }

  async function leaveParty() {
    if (!activeParty.value) return

    try {
      await api.delete(`/api/parties/${activeParty.value.guid}/leave`)

      resetState()
    } catch (error) {
      logger.error('Failed to leave party:', error)
      // Reset state anyway
      resetState()
    }
  }

  async function endParty() {
    if (!activeParty.value || !isHost.value) return

    try {
      await api.delete(`/api/parties/${activeParty.value.guid}`)

      resetState()
    } catch (error) {
      logger.error('Failed to end party:', error)
    }
  }

  let refreshRevision = 0
  async function refreshMembership(heartbeat) {
    const id = activeParty.value?.guid
    if (!id) return
    try {
      if (heartbeat) {
        await api.post(`/api/parties/${id}/heartbeat`)
        return
      }
      const revision = ++refreshRevision
      const { data } = await api.get(`/api/parties/${id}`)
      if (activeParty.value?.guid !== id || data?.guid !== id) return
      if (revision !== refreshRevision) return activeParty.value
      activeParty.value = data
      members.value = data.members || []
      return data
    } catch (error) {
      if (activeParty.value?.guid === id && [403, 404].includes(error.response?.status)) {
        resetState()
      }
      logger.warn('Failed to refresh party membership', error.response?.status)
    }
  }

  const sendHeartbeat = () => refreshMembership(true)
  const fetchPartyDetails = () => refreshMembership(false)

  function gameTarget() {
    const room = activeParty.value
    if (room?.media_type !== 'game' || !room.media_id || !room.game_session_id) return null
    return {
      name: 'play',
      params: { id: room.media_id },
      query: { type: 'game', mode: 'join', session: room.game_session_id, party: room.guid },
    }
  }

  async function setGameMode(mode) {
    const room = activeParty.value
    if (!room || !isHost.value || room.game_session_id || room.game_mode === mode) return
    const { data } = await api.patch(`/api/parties/${room.guid}`, { game_mode: mode })
    if (activeParty.value?.guid === room.guid && !activeParty.value.game_session_id) {
      activeParty.value.game_mode = data.game_mode
    }
  }

  async function changeController(action, target) {
    const room = activeParty.value
    if (!room?.game_session_id || controllerBusy.value) return
    controllerBusy.value = true
    try {
      await api.post(`/api/parties/${room.guid}/controller`, {
        game_session_id: room.game_session_id,
        action,
        ...(target ? { target } : {}),
      })
    } finally {
      if (activeParty.value?.guid === room.guid) await fetchPartyDetails()
      controllerBusy.value = false
    }
  }

  async function fetchDirectory() {
    const { data } = await api.get('/api/parties')
    return data
  }

  async function kickMember(userId) {
    if (!activeParty.value || !isHost.value) return

    try {
      await api.delete(`/api/parties/${activeParty.value.guid}/members/${userId}`)
      members.value = members.value.filter((m) => m.user_id !== userId)
    } catch (error) {
      logger.error('Failed to kick member:', error)
    }
  }

  function updateMemberStatus(userId, updates) {
    const memberIndex = members.value.findIndex((m) => m.user_id === userId)
    if (memberIndex !== -1) {
      members.value[memberIndex] = {
        ...members.value[memberIndex],
        ...updates,
      }
    }
  }

  function addMember(member) {
    const existingIndex = members.value.findIndex((m) => m.user_id === member.user_id)
    if (existingIndex === -1) {
      members.value.push(member)
    } else {
      members.value[existingIndex] = member
    }
  }

  function removeMember(userId) {
    members.value = members.value.filter((m) => m.user_id !== userId)
  }

  function updateSyncState(data) {
    syncState.value = {
      currentTime: data.current_time,
      isPlaying: data.is_playing,
      playbackRate: data.playback_rate || 1.0,
      lastSyncAt: new Date(),
    }
  }

  function resetState() {
    stopHeartbeat()
    cancelCouch()
    launch = null
    refreshRevision++
    activeParty.value = null
    members.value = []
    isHost.value = false
    isConnected.value = false
    syncState.value = {
      currentTime: 0,
      isPlaying: false,
      playbackRate: 1.0,
      lastSyncAt: null,
    }
  }

  // Start heartbeat interval when party is active
  let heartbeatInterval = null
  function startHeartbeat() {
    if (heartbeatInterval) {
      clearInterval(heartbeatInterval)
    }
    const beat = async () => {
      if (!isInParty.value) return
      await sendHeartbeat()
      // Repair a missed media change or handover after network loss.
      if (isInParty.value) await fetchPartyDetails()
    }
    heartbeatInterval = setInterval(beat, activeParty.value?.media_type === 'game' ? 10000 : 30000)
  }

  function stopHeartbeat() {
    if (heartbeatInterval) {
      clearInterval(heartbeatInterval)
      heartbeatInterval = null
    }
  }

  return {
    // State
    activeParty,
    members,
    isHost,
    isConnected,
    syncState,

    // Computed
    isInParty,
    partyCode,
    memberCount,
    connectedMembers,

    // Actions
    controlsParty,
    controllerBusy,
    changeController,
    gameTarget,
    setGameMode,
    couchSelection,
    browseCouch,
    cancelCouch,
    choosingGame,
    selectGame,
    planGame,
    takeGameLaunch,
    planScreens,
    takeScreens,
    createParty,
    joinParty,
    restoreParty,
    leaveParty,
    endParty,
    sendHeartbeat,
    fetchPartyDetails,
    fetchDirectory,
    updateMemberStatus,
    addMember,
    kickMember,
    removeMember,
    updateSyncState,
    resetState,
    startHeartbeat,
    stopHeartbeat,
  }
})
