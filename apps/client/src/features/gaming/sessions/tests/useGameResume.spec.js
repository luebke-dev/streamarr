import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { useGameResume } from 'src/features/gaming/sessions/useGameResume'
const api = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: { guid: 'self' } }) }))
vi.mock('src/platform/authStorage', () => ({
  getConfiguredServerUrl: () => 'https://server.example',
  getServerUrl: () => 'https://server.example',
}))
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

it('rechecks the parked session without previews at click time even with another device playing', async () => {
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

it('previews the matching active game but keeps the parked resume target and never joins automatically', async () => {
  const running = { ...parked, session_id: 'live', devices: 1, preview_ticket: 'one' }
  api.get.mockResolvedValue({
    data: [
      { ...running, media_id: 'another', session_id: 'other' },
      { ...parked, preview: 'suspended' },
      running,
    ],
  })
  id.value = 'game'
  await flushPromises()
  expect(api.get).toHaveBeenCalledTimes(1)
  expect(api.get).toHaveBeenCalledWith('/api/coordinator/sessions', {
    params: { previews: true, live_preview: true },
  })
  expect(player.preview.value).toEqual(running)
  expect(player.session.value).toEqual({ ...parked, preview: 'suspended' })
  id.value = 'unrelated'
  expect(player.preview.value).toBeUndefined()
  id.value = null
  expect(player.preview.value).toBeUndefined()
  expect(router.push).not.toHaveBeenCalled()
})

it('shares polling, honors disabled previews and does not interfere with remote controls', async () => {
  const live = { ...parked, devices: 2, preview_ticket: 'granted' }
  api.get.mockResolvedValueOnce({ data: [live] })
  const remote = scope.run(() => useGameResume(id, router, warn, () => false))
  id.value = 'game'
  await flushPromises()
  expect(remote.preview.value).toEqual(live)
  expect(remote.session.value).toBeNull()
  expect(api.get).toHaveBeenCalledTimes(1)
  api.get.mockResolvedValueOnce({ data: [{ ...live, preview_ticket: undefined }] })
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(player.preview.value).toBeUndefined()
  expect(remote.preview.value).toBeUndefined()
  expect(player.session.value.session_id).toBe(live.session_id)
  expect(router.push).not.toHaveBeenCalled()
})

it('continues previewing after parking without joining, drops it when the session expires', async () => {
  const running = { ...parked, devices: 1, preview_ticket: 'active' }
  const suspended = {
    ...parked,
    parked: true,
    preview_ticket: 'parked',
    park_remaining_seconds: 18,
  }
  api.get.mockResolvedValueOnce({ data: [running] })
  id.value = 'game'
  await flushPromises()
  expect(player.preview.value).toEqual(running)
  api.get.mockResolvedValueOnce({ data: [suspended] })
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(player.preview.value).toEqual(suspended)
  api.get.mockResolvedValueOnce({ data: [] })
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(player.preview.value).toBeUndefined()
  expect(router.push).not.toHaveBeenCalled()
  expect(api.get).toHaveBeenCalledTimes(3)
  expect(api.get.mock.calls.every(([url]) => url.endsWith('/sessions'))).toBe(true)
})
