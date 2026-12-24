import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { api } from 'src/shared/api/client'
import { useMediaUserData } from '../useMediaUserData'

vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }))
vi.mock('src/shared/api/responseCache', () => ({ invalidateApiCache: vi.fn() }))

let scope, guid, state
beforeEach(() => {
  scope = effectScope()
  guid = ref('game')
  state = scope.run(() => useMediaUserData(guid, () => ({ guid: guid.value, typePrefix: 'games' })))
})
afterEach(() => {
  scope.stop()
  vi.resetAllMocks()
})

it('gets the last played date, monitored favorite and played state from one user-data read', async () => {
  const date = '2025-01-03T08:30:33Z'
  api.get.mockResolvedValueOnce({
    data: { is_played: true, is_favorite: true, favorite_monitored: true, last_played_at: date },
  })
  await state.load()
  expect(api.get).toHaveBeenCalledExactlyOnceWith('/api/media/game/user-data')
  expect(state.lastPlayed.value).toBe(new Date(date).toLocaleDateString())
  expect(state.isPlayed.value).toBe(true)
  expect(state.favorite.isFavorited.value).toBe(true)
  expect(state.favorite.monitored.value).toBe(true)
})

it('ignores a stale response after moving away and back to the same entry', async () => {
  const pending = Promise.withResolvers()
  api.get.mockReturnValueOnce(pending.promise)
  const loading = state.load()
  guid.value = 'other'
  guid.value = 'game'
  pending.resolve({ data: { is_favorite: true } })
  await loading
  expect(state.data.value).toBeNull()
  expect(state.favorite.isFavorited.value).toBe(false)
})

it('serializes toggles and does not apply the previous played state to another game', async () => {
  const pending = Promise.withResolvers()
  api.post.mockReturnValueOnce(pending.promise)
  const saving = state.togglePlayed()
  await state.togglePlayed()
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/api/media/game/played')
  guid.value = 'other'
  expect(state.togglingPlayed.value).toBe(false)
  pending.resolve({ data: { is_played: true } })
  await saving
  expect(state.isPlayed.value).toBe(false)
})

it('does not let a late favorite toggle clear the new pending state', async () => {
  const first = Promise.withResolvers()
  const second = Promise.withResolvers()
  api.post.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
  const old = state.favorite.toggle()
  await state.favorite.toggle()
  guid.value = 'other'
  const current = state.favorite.toggle()
  first.resolve({ data: { is_favorited: true } })
  expect(await old).toBe(false)
  expect(state.favorite.isFavorited.value).toBe(false)
  expect(state.favorite.toggling.value).toBe(true)
  second.resolve({ data: { is_favorited: true } })
  expect(await current).toBe(true)
  expect(state.favorite.isFavorited.value).toBe(true)
  expect(state.favorite.toggling.value).toBe(false)
})
