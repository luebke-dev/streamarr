import { effectScope, nextTick, ref, shallowReactive } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useGameParty } from 'src/features/parties/useGameParty'

const notice = vi.hoisted(() => vi.fn())
vi.mock('quasar', () => ({ Notify: { create: notice } }))

function setup(room = null) {
  const store = shallowReactive({
    activeParty: room,
    isHost: true,
    takeGameLaunch: vi.fn(),
    endParty: vi.fn(),
    createParty: vi.fn(
      async (media_id) => (store.activeParty = { guid: 'group', media_type: 'game', media_id }),
    ),
    fetchPartyDetails: vi.fn(async () => store.activeParty),
    restoreParty: vi.fn(async () => store.activeParty),
  })
  const route = { query: {} }
  const contentInfo = ref({ title: 'Test' })
  const scope = effectScope()
  const game = scope.run(() =>
    useGameParty({
      uuid: ref('title'),
      route,
      contentInfo,
      store,
      auth: { user: { guid: 'guest' } },
      t: (key) => key,
    }),
  )
  return { game, store, route, contentInfo, scope }
}

describe('game parties', () => {
  it('shares normal starts only with playback control and never shares launchers or remote commands', async () => {
    for (const room of [
      null,
      { guid: 'room' },
      { guid: 'room', media_id: 'other', media_type: 'movie' },
    ]) {
      const { game, store, contentInfo, route, scope } = setup(room)
      expect(await game.prepare()).toBe(room?.guid ?? null)
      expect(store.createParty).not.toHaveBeenCalled()
      store.isHost = false
      expect(await game.prepare()).toBeNull()
      if (room) {
        store.activeParty = { ...room, allow_control: true }
        expect(await game.prepare()).toBe('room')
        route.query.play_command = 'remote'
        expect(await game.prepare()).toBeNull()
        delete route.query.play_command
      }
      contentInfo.value.extra_data = { launcher: 'steam' }
      expect(await game.prepare()).toBeNull()
      route.query.lobby = 'forged'
      await expect(game.prepare()).rejects.toThrow('party.noLaunch')
      scope.stop()
    }
  })
  it('restores a parked couch layout without giving a party spectator local pads', async () => {
    const { game, route, scope } = setup()
    const target = { session_id: 'attached' }
    route.query = { pads: '3' }
    expect(await game.prepare(target)).toBeNull()
    expect(game.localPads.value).toBe(3)
    route.query = { pads: '99' }
    await game.prepare(target)
    expect(game.localPads.value).toBeNull()
    route.query = { pads: '3', party: 'other' }
    await expect(game.prepare(target)).rejects.toThrow('party.unavailable')
    expect(game.localPads.value).toBeNull()
    scope.stop()
  })

  it('follows a reassigned controller only for the same guest and session', async () => {
    const { game, store, route, scope } = setup()
    route.query = { party: 'room', session: 'attached' }
    store.isHost = false
    game.started({ controller: 2, session_id: 'attached' })
    async function refresh(slot, id = 'attached', connected = true) {
      store.activeParty = {
        guid: 'room',
        game_session_id: id,
        controllers_available: 0,
        members: [
          { user_id: 'someone', controller: 2, is_connected: true },
          { user_id: 'guest', controller: slot, is_connected: connected },
        ],
      }
      await nextTick()
    }
    await refresh(3)
    expect(game.controller.value).toBe(3)
    await refresh(4, 'different')
    await refresh(2, 'attached', false)
    expect(game.controller.value).toBe(3)
    await refresh(null)
    expect(game.controller.value).toBe(0)
    await refresh(1)
    expect(game.controller.value).toBe(1)
    expect(game.guest.value).toBe(true)
    await refresh(4)
    expect(game.controller.value).toBe(4)
    scope.stop()
  })
  it('consumes an explicit host choice once, including retries, without creating an extra party', async () => {
    const { game, store, route, scope } = setup({
      guid: 'room',
      media_type: 'game',
      media_id: 'title',
    })
    route.query.lobby = 'one'
    store.takeGameLaunch.mockReturnValueOnce({ room: 'room' })
    const id = await game.prepare()
    expect(id).toBe('room')
    expect(await game.prepare()).toBe(id)
    expect(store.takeGameLaunch).toHaveBeenCalledTimes(1)
    expect(store.createParty).not.toHaveBeenCalled()
    game.started({ partyShared: true }, id)
    expect(game.controller.value).toBe(1)
    expect(store.fetchPartyDetails).toHaveBeenCalled()
    scope.stop()
  })
  it('cannot share on a forged link, changed room or changed role', async () => {
    for (const offer of [null, { room: 'other' }, { room: 'room' }]) {
      const { game, store, route, scope } = setup({ guid: 'room' })
      route.query.lobby = 'one'
      store.takeGameLaunch.mockReturnValueOnce(offer)
      store.isHost = offer?.room !== 'room'
      await expect(game.prepare()).rejects.toThrow('party.noLaunch')
      scope.stop()
    }
  })
  it('keeps an existing party if sharing fails', async () => {
    const { game, store, route, scope } = setup({ guid: 'room' })
    store.takeGameLaunch.mockReturnValueOnce({ room: 'room' })
    route.query.lobby = 'one'
    game.started({ party_shared: false }, await game.prepare())
    expect(game.controller.value).toBe(0)
    expect(store.endParty).not.toHaveBeenCalled()
    expect(notice).toHaveBeenCalledWith(expect.objectContaining({ message: 'party.privateStart' }))
    scope.stop()
  })
  it('keeps couch controllers local', async () => {
    const { game, store, route, scope } = setup()
    route.query.lobby = 'one'
    store.takeGameLaunch.mockReturnValueOnce({ pads: 3 })
    expect(await game.prepare()).toBeNull()
    expect(game.localPads.value).toBe(3)
    expect(store.createParty).not.toHaveBeenCalled()
    scope.stop()
  })
  it('requires a matching group and game before taking a controller on reload', async () => {
    const { game, store, route, scope } = setup({
      guid: 'room',
      media_id: 'title',
      game_session_id: 'shared',
    })
    route.query.party = 'room'
    await expect(game.prepare({ session_id: 'different' })).rejects.toThrow('party.unavailable')
    expect(await game.prepare({ session_id: 'shared' })).toBeNull()
    game.started({ controller: 4 })
    expect(game.controller.value).toBe(4)
    expect(store.createParty).not.toHaveBeenCalled()
    scope.stop()
  })
  it('restores host controls only when the running session matches on web and desktop', () => {
    for (const result of [{ session_id: 'attached' }, { sessionId: 'attached' }]) {
      const { game, store, scope } = setup({ guid: 'room', game_session_id: 'attached' })
      game.started({ session_id: 'private' })
      expect(game.controller.value).toBe(0)
      store.isHost = false
      game.started(result)
      expect(game.controller.value).toBe(0)
      store.isHost = true
      game.started(result)
      expect(game.controller.value).toBe(1)
      scope.stop()
    }
  })
})
