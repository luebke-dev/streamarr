import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { api } from 'boot/axios'
import { useAuthStore } from 'stores/auth'
import { logger } from 'src/utils/logger'

export const usePartyStore = defineStore('watchParty', () => {
  // State
  const activeParty = ref(null)
  const members = ref([])
  const isHost = ref(false)
  const isConnected = ref(false)
  const rosterVisible = ref(false)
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

  // Actions
  function activate(party, host) {
    activeParty.value = party
    members.value = party.members || []
    isHost.value = host
    return party
  }

  async function createParty(mediaId = null, mediaType = null, options = {}) {
    const payload = {
      name: options.name || null,
      allow_control: options.allowControl || false,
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

  async function refreshMembership(heartbeat) {
    const id = activeParty.value?.guid
    if (!id) return
    try {
      if (heartbeat) {
        await api.post(`/api/parties/${id}/heartbeat`)
        return
      }
      const { data } = await api.get(`/api/parties/${id}`)
      if (activeParty.value?.guid !== id) return
      activeParty.value = data
      members.value = data.members || []
      return data
    } catch (error) {
      if (activeParty.value?.guid === id && [403, 404].includes(error.response?.status)) {
        resetState()
      }
      logger.warn('Failed to refresh watch party membership', error.response?.status)
    }
  }

  const sendHeartbeat = () => refreshMembership(true)
  const fetchPartyDetails = () => refreshMembership(false)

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
      // A room may be created while its host is still choosing a game.
      if (
        isInParty.value &&
        (!activeParty.value.media_id ||
          (activeParty.value.media_type === 'game' &&
            (rosterVisible.value || !activeParty.value.game_session_id)))
      ) {
        await fetchPartyDetails()
      }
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
    rosterVisible,
    startHeartbeat,
    stopHeartbeat,
  }
})
