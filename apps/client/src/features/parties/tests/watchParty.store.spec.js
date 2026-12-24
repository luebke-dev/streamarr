import { describe, it, expect, vi, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

const mockApi = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), delete: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api: mockApi }))

import { mount } from '@vue/test-utils'
import { usePartyWebSocket } from 'src/features/parties/usePartyWebSocket'
const ws = vi.hoisted(() => ({
  sendWatchPartySync: vi.fn(),
  onReconnected: vi.fn(),
  subscribe: vi.fn(),
  unsubscribe: vi.fn(),
}))
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => ws }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: { guid: 'self' } }) }))
const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))

import { usePartyStore } from 'src/features/parties/party'

describe('usePartyStore', () => {
  it('creates an empty party and consumes the ordinary library launch once', async () => {
    const s = usePartyStore()
    mockApi.post.mockResolvedValueOnce({ data: { guid: 'room' } })
    await s.createParty(null, null, { gameMode: 'multi' })
    expect(mockApi.post).toHaveBeenCalledWith('/api/parties', {
      name: null,
      allow_control: false,
      game_mode: 'multi',
    })
    expect(s.selectGame({ guid: 'store', extra_data: { launcher: 'steam' } })).toBeNull()
    const { query } = s.selectGame({ guid: 'g' })
    expect(s.takeGameLaunch(query.lobby, 'g')).toMatchObject({ room: 'room', mediaId: 'g' })
    expect(s.takeGameLaunch(query.lobby, 'g')).toBeNull()
    s.activeParty.game_session_id = 'already-started'
    expect(s.selectGame({ guid: 'other' })).toBeNull()
    s.resetState()
    s.activeParty = { guid: 'room' }
    expect(s.selectGame({ guid: 'g' })).toBeNull()
    s.activeParty.allow_control = true
    expect(s.selectGame({ guid: 'g' }).name).toBe('play')
  })

  it('selects separate games through the library and reuses P1 only for matching seats', () => {
    const s = usePartyStore()
    const seats = [
      { kind: 'guest', same: true },
      { kind: 'account', same: false },
      { kind: 'guest', same: false },
    ]
    expect(s.browseCouch({ count: 4, seats, layout: 'grid' })).toBe(true)
    expect(s.selectGame({ guid: 'first', title: 'Racing' })).toEqual({ path: '/games' })
    expect(s.couchSelection.index).toBe(2)
    expect(s.selectGame({ guid: 'store', launcher: 'steam' })).toBeNull()
    expect(s.couchSelection.index).toBe(2)
    expect(s.selectGame({ guid: 'second' })).toEqual({ path: '/games' })
    const target = s.selectGame({ guid: 'third' })
    expect(target.name).toBe('couch-play')
    expect(s.couchSelection).toBeNull()
    const plan = s.takeScreens(target.query.lobby)
    expect(plan.screens.map((g) => [g.kind, g.mediaId])).toEqual([
      ['host', 'first'],
      ['guest', 'first'],
      ['account', 'second'],
      ['guest', 'third'],
    ])
    expect(plan.layout).toBe('grid')
    expect(s.takeScreens(target.query.lobby)).toBeNull()
  })

  it('uses the chosen local controller count and never retains it after cancellation', () => {
    const s = usePartyStore()
    s.browseCouch({ count: 4 })
    s.cancelCouch()
    expect(s.selectGame({ guid: 'g' })).toBeNull()
    s.browseCouch({ count: 3 })
    const target = s.selectGame({ guid: 'g' })
    expect(s.takeGameLaunch(target.query.lobby, 'g')).toMatchObject({ pads: 3, room: null })
    s.browseCouch({ count: 2 })
    s.resetState()
    expect(s.couchSelection).toBeNull()
  })

  beforeEach(() => {
    vi.clearAllMocks()
    mockApi.get.mockResolvedValue({ data: {} })
    mockApi.post.mockResolvedValue({ data: {} })
    mockApi.delete.mockResolvedValue({ data: {} })
    setActivePinia(createPinia())
  })

  describe('initial state', () => {
    it('starts with no active party', () => {
      const store = usePartyStore()
      expect(store.activeParty).toBeNull()
    })

    it('starts with empty members list', () => {
      const store = usePartyStore()
      expect(store.members).toEqual([])
    })

    it('starts as not the host', () => {
      const store = usePartyStore()
      expect(store.isHost).toBe(false)
    })

    it('starts disconnected', () => {
      const store = usePartyStore()
      expect(store.isConnected).toBe(false)
    })

    it('starts with default sync state', () => {
      const store = usePartyStore()
      expect(store.syncState).toEqual({
        currentTime: 0,
        isPlaying: false,
        playbackRate: 1.0,
        lastSyncAt: null,
      })
    })
  })

  describe('computed: isInParty', () => {
    it('is false when activeParty is null', () => {
      const store = usePartyStore()
      expect(store.isInParty).toBe(false)
    })

    it('is true when activeParty is set', () => {
      const store = usePartyStore()
      store.activeParty = { guid: 'party-1', party_code: 'ABC123' }
      expect(store.isInParty).toBe(true)
    })
  })

  describe('computed: partyCode', () => {
    it('returns null when no active party', () => {
      const store = usePartyStore()
      expect(store.partyCode).toBeNull()
    })

    it('returns party_code from active party', () => {
      const store = usePartyStore()
      store.activeParty = { guid: 'party-1', party_code: 'XYZ789' }
      expect(store.partyCode).toBe('XYZ789')
    })
  })

  describe('computed: memberCount', () => {
    it('returns 0 for empty members', () => {
      const store = usePartyStore()
      expect(store.memberCount).toBe(0)
    })

    it('returns the correct member count', () => {
      const store = usePartyStore()
      store.members = [
        { user_id: 'u1', is_connected: true },
        { user_id: 'u2', is_connected: false },
      ]
      expect(store.memberCount).toBe(2)
    })
  })

  describe('computed: connectedMembers', () => {
    it('filters to only connected members', () => {
      const store = usePartyStore()
      store.members = [
        { user_id: 'u1', is_connected: true },
        { user_id: 'u2', is_connected: false },
        { user_id: 'u3', is_connected: true },
      ]
      expect(store.connectedMembers).toHaveLength(2)
      expect(store.connectedMembers.every((m) => m.is_connected)).toBe(true)
    })

    it('returns empty array when no members are connected', () => {
      const store = usePartyStore()
      store.members = [{ user_id: 'u1', is_connected: false }]
      expect(store.connectedMembers).toEqual([])
    })
  })

  describe('createParty', () => {
    it('sets activeParty and marks as host on success', async () => {
      const partyData = { guid: 'p-guid', party_code: 'NEW123', members: [] }
      mockApi.post.mockResolvedValue({ data: partyData })

      const store = usePartyStore()
      const result = await store.createParty()

      expect(store.activeParty).toEqual(partyData)
      expect(store.isHost).toBe(true)
      expect(result).toEqual(partyData)
    })

    it('uses response members list', async () => {
      const partyData = {
        guid: 'p-guid',
        party_code: 'NEW123',
        members: [{ user_id: 'host', is_connected: true }],
      }
      mockApi.post.mockResolvedValue({ data: partyData })

      const store = usePartyStore()
      await store.createParty()

      expect(store.members).toEqual(partyData.members)
    })

    it('sends correct payload with name and allow_control', async () => {
      mockApi.post.mockResolvedValue({ data: { party_code: 'X', members: [] } })
      const store = usePartyStore()
      await store.createParty(null, null, { name: 'Movie Night', allowControl: true })

      expect(mockApi.post).toHaveBeenCalledWith('/api/parties', {
        name: 'Movie Night',
        allow_control: true,
      })
    })

    it('includes media_id and media_type when provided', async () => {
      mockApi.post.mockResolvedValue({ data: { party_code: 'X', members: [] } })
      const store = usePartyStore()
      await store.createParty('movie-guid', 'movies')

      const payload = mockApi.post.mock.calls[0][1]
      expect(payload.media_id).toBe('movie-guid')
      expect(payload.media_type).toBe('movies')
    })

    it('rethrows on failure', async () => {
      mockApi.post.mockRejectedValue(new Error('API error'))
      const store = usePartyStore()
      await expect(store.createParty()).rejects.toThrow('API error')
    })
  })

  describe('joinParty', () => {
    it('sets activeParty and isHost: false on success', async () => {
      const partyData = { guid: 'p-guid', party_code: 'JOIN1', members: [] }
      mockApi.post.mockResolvedValue({ data: partyData })

      const store = usePartyStore()
      const result = await store.joinParty({ party_code: 'JOIN1' })

      expect(store.activeParty).toEqual(partyData)
      expect(store.isHost).toBe(false)
      expect(result).toEqual(partyData)
    })

    it('sends party_code in request body', async () => {
      mockApi.post.mockResolvedValue({ data: { party_code: 'JOIN1', members: [] } })
      const store = usePartyStore()
      await store.joinParty({ party_code: 'JOIN1' })

      expect(mockApi.post).toHaveBeenCalledWith('/api/parties/join', {
        party_code: 'JOIN1',
      })
    })

    it('rethrows on failure', async () => {
      mockApi.post.mockRejectedValue({ response: { data: { detail: 'Party not found' } } })
      const store = usePartyStore()
      await expect(store.joinParty({ party_code: 'INVALID' })).rejects.toBeTruthy()
    })
  })

  describe('leaveParty', () => {
    it('does nothing when no active party', async () => {
      const store = usePartyStore()
      await store.leaveParty()
      expect(mockApi.delete).not.toHaveBeenCalled()
    })

    it('calls DELETE leave endpoint and resets state', async () => {
      const store = usePartyStore()
      store.activeParty = { guid: 'p-guid', party_code: 'X' }
      store.members = [{ user_id: 'u1' }]
      store.isHost = true

      await store.leaveParty()

      expect(mockApi.delete).toHaveBeenCalledWith('/api/parties/p-guid/leave')
      expect(store.activeParty).toBeNull()
      expect(store.members).toEqual([])
      expect(store.isHost).toBe(false)
    })

    it('resets state even when API call fails', async () => {
      mockApi.delete.mockRejectedValue(new Error('Network error'))
      const store = usePartyStore()
      store.activeParty = { guid: 'p-guid' }

      await store.leaveParty()

      expect(store.activeParty).toBeNull()
    })
  })

  describe('addMember', () => {
    it('adds a new member to the list', () => {
      const store = usePartyStore()
      const member = { user_id: 'u1', username: 'Alice', is_connected: true }
      store.addMember(member)
      expect(store.members).toContainEqual(member)
    })

    it('updates an existing member instead of duplicating', () => {
      const store = usePartyStore()
      store.members = [{ user_id: 'u1', username: 'Alice', is_connected: false }]
      store.addMember({ user_id: 'u1', username: 'Alice', is_connected: true })
      expect(store.members).toHaveLength(1)
      expect(store.members[0].is_connected).toBe(true)
    })
  })

  describe('removeMember', () => {
    it('removes the member with the given userId', () => {
      const store = usePartyStore()
      store.members = [{ user_id: 'u1' }, { user_id: 'u2' }]
      store.removeMember('u1')
      expect(store.members).toHaveLength(1)
      expect(store.members[0].user_id).toBe('u2')
    })

    it('does nothing when userId is not found', () => {
      const store = usePartyStore()
      store.members = [{ user_id: 'u1' }]
      store.removeMember('u99')
      expect(store.members).toHaveLength(1)
    })
  })

  describe('updateMemberStatus', () => {
    it('merges updates into the matching member', () => {
      const store = usePartyStore()
      store.members = [{ user_id: 'u1', is_connected: false, current_time: 0 }]
      store.updateMemberStatus('u1', { is_connected: true, current_time: 42 })
      expect(store.members[0]).toMatchObject({ is_connected: true, current_time: 42 })
    })

    it('does nothing when userId is not found', () => {
      const store = usePartyStore()
      store.members = [{ user_id: 'u1', is_connected: false }]
      store.updateMemberStatus('u99', { is_connected: true })
      expect(store.members[0].is_connected).toBe(false)
    })
  })

  describe('updateSyncState', () => {
    it('updates syncState from data object', () => {
      const store = usePartyStore()
      store.updateSyncState({ current_time: 123, is_playing: true, playback_rate: 1.5 })
      expect(store.syncState.currentTime).toBe(123)
      expect(store.syncState.isPlaying).toBe(true)
      expect(store.syncState.playbackRate).toBe(1.5)
      expect(store.syncState.lastSyncAt).toBeInstanceOf(Date)
    })

    it('defaults playbackRate to 1.0 when not provided', () => {
      const store = usePartyStore()
      store.updateSyncState({ current_time: 0, is_playing: false })
      expect(store.syncState.playbackRate).toBe(1.0)
    })
  })

  describe('resetState', () => {
    it('clears all state to defaults', () => {
      const store = usePartyStore()
      store.activeParty = { guid: 'p-guid' }
      store.members = [{ user_id: 'u1' }]
      store.isHost = true
      store.isConnected = true

      store.resetState()

      expect(store.activeParty).toBeNull()
      expect(store.members).toEqual([])
      expect(store.isHost).toBe(false)
      expect(store.isConnected).toBe(false)
      expect(store.syncState).toEqual({
        currentTime: 0,
        isPlaying: false,
        playbackRate: 1.0,
        lastSyncAt: null,
      })
    })
  })

  describe('syncPlayback over WebSocket', () => {
    it('follows exactly one server-confirmed game as a viewer, ignoring stale pushes and host echoes', async () => {
      const store = usePartyStore()
      store.activeParty = { guid: 'party', media_type: 'movie', media_id: 'old' }
      const view = mount({
        setup() {
          usePartyWebSocket().initialize()
          return {}
        },
        render: () => null,
      })
      const receive = ws.subscribe.mock.calls[0][2]
      const room = {
        guid: 'party',
        media_type: 'game',
        media_id: 'game',
        game_session_id: 'live',
        game_host_id: 'other',
      }
      mockApi.get.mockResolvedValue({ data: room })
      receive('party_media_changed', { party_id: 'other', media_type: 'game', media_id: 'ignore' })
      expect(mockApi.get).not.toHaveBeenCalled()
      receive('party_media_changed', { party_id: 'party', media_type: 'game', media_id: 'stale' })
      await vi.waitFor(() => expect(push).toHaveBeenCalledTimes(1))
      expect(push).toHaveBeenCalledWith({
        name: 'play',
        params: { id: 'game' },
        query: { type: 'game', party: 'party', session: 'live', mode: 'join' },
      })
      expect(mockApi.post).not.toHaveBeenCalled()
      await store.fetchPartyDetails()
      mockApi.get.mockResolvedValue({
        data: { ...room, game_host_id: 'self', game_session_id: 'next' },
      })
      await store.fetchPartyDetails()
      expect(push).toHaveBeenCalledTimes(1)
      view.unmount()
    })

    it('claims a controller only for the current game without sending another player ID', async () => {
      const store = usePartyStore()
      store.activeParty = { guid: 'party', game_session_id: 'sid' }
      await store.changeController('claim')
      expect(mockApi.post).toHaveBeenCalledWith('/api/parties/party/controller', {
        action: 'claim',
        game_session_id: 'sid',
      })
    })

    function mountSync() {
      return mount({ setup: usePartyWebSocket, render: () => null })
    }

    it('does nothing when no active party', () => {
      const view = mountSync()
      expect(view.vm.syncPlayback(100, true)).toBe(false)
      expect(ws.sendWatchPartySync).not.toHaveBeenCalled()
      view.unmount()
    })

    it('ignores a stale revocation and clears the active group on access loss', () => {
      const store = usePartyStore()
      store.activeParty = { guid: 'active' }
      const view = mountSync()
      view.vm.subscribe('active')
      const receive = ws.subscribe.mock.calls[0][2]
      receive('party_access_lost', { party_id: 'previous' })
      expect(store.isInParty).toBe(true)
      receive('party_access_lost', { party_id: 'active' })
      expect(store.isInParty).toBe(false)
      view.unmount()
    })

    it('sends position and speed and applies sync from another participant', () => {
      const store = usePartyStore()
      store.activeParty = { guid: 'p-guid' }
      const view = mountSync()
      view.vm.subscribe('p-guid')
      view.vm.syncPlayback(120, true, 1.25)
      expect(ws.sendWatchPartySync).toHaveBeenCalledWith('p-guid', 120, true, 1.25)
      const receive = ws.subscribe.mock.calls[0][2]
      receive('party_sync', {
        party_id: 'p-guid',
        from_user_id: 'other',
        current_time: 125,
        is_playing: true,
        playback_rate: 1.25,
      })
      expect(store.syncState).toMatchObject({
        currentTime: 125,
        isPlaying: true,
        playbackRate: 1.25,
      })
      receive('party_sync', { party_id: 'p-guid', from_user_id: 'self', current_time: 0 })
      expect(store.syncState.currentTime).toBe(125)
      view.unmount()
      expect(ws.unsubscribe).toHaveBeenCalledWith('party', 'p-guid', receive)
    })
  })

  it('can restore but never silently rejoin a membership from a deep link', async () => {
    const store = usePartyStore()
    const guid = '22731c75-6bea-48b0-9547-5ddbde9417ef'
    const party = { guid, owner_id: 'other', media_type: 'game', game_session_id: 'shared' }
    mockApi.get.mockResolvedValue({ data: party })
    expect(await store.restoreParty('invalid')).toBeNull()
    expect(mockApi.get).not.toHaveBeenCalled()
    expect(await store.restoreParty(guid)).toEqual(party)
    expect(store.isHost).toBe(false)
    expect(mockApi.post).not.toHaveBeenCalled()
    mockApi.get.mockRejectedValueOnce({ response: { status: 403 } })
    await store.restoreParty(guid)
    expect(store.activeParty).toBeNull()
  })

  it('repairs missed controller changes in the background', async () => {
    vi.useFakeTimers()
    const store = usePartyStore()
    try {
      const room = {
        guid: 'game-room',
        media_id: 'game',
        media_type: 'game',
        game_session_id: 'session',
      }
      store.activeParty = room
      mockApi.get.mockResolvedValue({ data: { ...room, members: [{ controller: 2 }] } })
      store.startHeartbeat()
      await vi.advanceTimersByTimeAsync(10000)
      expect(store.members[0].controller).toBe(2)
      expect(mockApi.get).toHaveBeenCalledTimes(1)
    } finally {
      store.resetState()
      vi.useRealTimers()
    }
  })

  it('refreshes game membership before the lease ends and stops on removal', async () => {
    vi.useFakeTimers()
    const store = usePartyStore()
    try {
      store.activeParty = {
        guid: 'game-room',
        media_id: 'game',
        media_type: 'game',
        game_session_id: 'session',
      }
      store.startHeartbeat()
      await vi.advanceTimersByTimeAsync(20000)
      expect(mockApi.post).toHaveBeenCalledTimes(2)
      expect(mockApi.post).toHaveBeenCalledWith('/api/parties/game-room/heartbeat')
      mockApi.post.mockRejectedValueOnce({ response: { status: 404 } })
      await vi.advanceTimersByTimeAsync(50000)
      expect(mockApi.post).toHaveBeenCalledTimes(3)
      expect(store.activeParty).toBeNull()
    } finally {
      store.resetState()
      vi.useRealTimers()
    }
  })

  describe('fetchDirectory', () => {
    it('calls GET /api/parties and returns data', async () => {
      const parties = { friends_only: true, parties: [{ guid: 'p1' }] }
      mockApi.get.mockResolvedValue({ data: parties })
      const store = usePartyStore()
      const result = await store.fetchDirectory()
      expect(mockApi.get).toHaveBeenCalledWith('/api/parties')
      expect(result).toEqual(parties)
    })

    it('distinguishes an empty directory from a network failure', async () => {
      mockApi.get.mockRejectedValue(new Error('Network error'))
      const store = usePartyStore()
      await expect(store.fetchDirectory()).rejects.toThrow('Network error')
    })

    it('sends only an ID to resume a visible group as its owner', async () => {
      const store = usePartyStore()
      mockApi.post.mockResolvedValue({ data: { guid: 'p1', owner_id: 'self', members: [] } })
      await store.joinParty({ party_id: 'p1' })
      expect(mockApi.post).toHaveBeenCalledWith('/api/parties/join', { party_id: 'p1' })
      expect(store.isHost).toBe(true)
    })
  })
})
