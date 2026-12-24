import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { useGameResume } from 'src/features/gaming/sessions/useGameResume'
const api = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/utils/logger', () => ({ logger: { debug: vi.fn() } }))
const parked = { media_id: 'game', session_id: 'parked', devices: 0 }
const router = { push: vi.fn() }
const warn = vi.fn()
let scope, id, player
beforeEach(() => {
  vi.resetAllMocks()
  scope = effectScope()
  id = ref(null)
  player = scope.run(() => useGameResume(id, router, warn))
})
afterEach(() => scope.stop())

it('resumes the parked session without fetching previews even with another device playing', async () => {
  api.get.mockResolvedValue({ data: [{ ...parked, session_id: 'remote', devices: 1 }, parked] })
  id.value = 'game'
  await flushPromises()
  expect(player.session.value).toEqual(parked)
  expect(await player.resume()).toBe(true)
  expect(api.get).toHaveBeenCalledWith('/api/coordinator/sessions', { params: { previews: false } })
  expect(router.push).toHaveBeenCalledWith({
    path: '/play/game',
    query: { type: 'game', session: 'parked', mode: 'join' },
  })
})
it('allows a new launch when only a different game is active', async () => {
  api.get.mockResolvedValue({ data: [parked] })
  id.value = 'other'
  expect(await player.resume()).toBe(false)
  expect(router.push).not.toHaveBeenCalled()
})
it.each([
  [[], 'gameSessionEnded'],
  [[{ ...parked, devices: 2 }], 'twoDevices'],
  [null, 'gameSessionCheckFailed'],
])('prevents a duplicate launch if the session changed to %j', async (data, warning) => {
  api.get.mockResolvedValueOnce({ data: [parked] })
  id.value = 'game'
  await flushPromises()
  if (data) api.get.mockResolvedValueOnce({ data })
  else api.get.mockRejectedValueOnce(new Error('offline'))
  expect(await player.resume()).toBe(true)
  expect(warn).toHaveBeenCalledWith('viewingHistory.' + warning)
  expect(router.push).not.toHaveBeenCalled()
})
it('ignores a pending click after navigating away', async () => {
  api.get.mockResolvedValue({ data: [parked] })
  id.value = 'game'
  const pending = player.resume()
  id.value = null
  expect(await pending).toBe(true)
  expect(player.session.value).toBeNull()
  expect(router.push).not.toHaveBeenCalled()
})
