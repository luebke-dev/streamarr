import { effectScope, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useGameParty } from 'src/composables/useGameParty'

const notice = vi.hoisted(() => vi.fn())
vi.mock('quasar', () => ({ Notify: { create: notice } }))

function setup(room = null) {
  const store = {
    activeParty: room,
    isHost: true,
    endParty: vi.fn(),
    createParty: vi.fn(
      async (media_id) => (store.activeParty = { guid: 'group', media_type: 'game', media_id }),
    ),
    fetchPartyDetails: vi.fn(async () => store.activeParty),
    restoreParty: vi.fn(async () => store.activeParty),
  }
  const route = { query: {} }
  const contentInfo = ref({ title: 'Test' })
  const scope = effectScope()
  const game = scope.run(() =>
    useGameParty({ uuid: ref('title'), route, contentInfo, store, t: (key) => key }),
  )
  return { game, store, route, contentInfo, scope }
}

describe('game parties', () => {
  it('does not share until explicitly enabled, never shares launchers or unrelated titles', async () => {
    for (const room of [null, { guid: 'room' }, { media_id: 'other', media_type: 'game' }]) {
      const { game, store, contentInfo, scope } = setup(room)
      expect(await game.prepare()).toBeNull()
      expect(store.createParty).not.toHaveBeenCalled()
      expect(game.canShareGame.value).toBe(!room?.media_id)
      contentInfo.value.extra_data = { launcher: 'steam' }
      expect(game.canShareGame.value).toBe(false)
      scope.stop()
    }
  })
  it('reuses the same group after waiting for a download', async () => {
    const { game, store, scope } = setup()
    game.shareGame.value = true
    const id = await game.prepare()
    expect(store.createParty).toHaveBeenCalledWith('title', 'game')
    expect(await game.prepare()).toBe(id)
    expect(store.createParty).toHaveBeenCalledTimes(1)
    game.started({ partyShared: true }, id)
    expect(game.controller.value).toBe(1)
    expect(store.fetchPartyDetails).toHaveBeenCalled()
    scope.stop()
  })
  it('only closes a newly created, still empty group on failed sharing', async () => {
    for (const existing of [null, { guid: 'existing' }]) {
      const { game, store, scope } = setup(existing)
      game.shareGame.value = true
      game.started({ party_shared: false }, await game.prepare())
      await Promise.resolve()
      expect(game.controller.value).toBe(0)
      expect(store.endParty).toHaveBeenCalledTimes(existing ? 0 : 1)
      expect(notice).toHaveBeenCalledWith(
        expect.objectContaining({ message: 'watchParty.privateStart' }),
      )
      scope.stop()
    }
  })
  it('requires a matching group and game before taking a controller on reload', async () => {
    const { game, store, route, scope } = setup({
      guid: 'room',
      media_id: 'title',
      game_session_id: 'shared',
    })
    route.query.party = 'room'
    await expect(game.prepare({ session_id: 'different' })).rejects.toThrow(
      'watchParty.unavailable',
    )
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
