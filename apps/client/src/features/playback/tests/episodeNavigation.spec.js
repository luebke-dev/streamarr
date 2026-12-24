import { afterEach, expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { useEpisodeNavigation } from 'src/features/playback/useEpisodeNavigation'
const api = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

let scope
function navigation() {
  const uuid = ref('first')
  scope = effectScope()
  const router = { replace: vi.fn(), back: vi.fn() }
  const nav = scope.run(() => useEpisodeNavigation({ uuid, contentType: ref('episode'), router }))
  return { uuid, router, ...nav }
}
afterEach(() => {
  scope.stop()
  api.get.mockReset()
})

it('shares startup, mount and end-of-playback navigation, including an empty neighbour', async () => {
  const nav = navigation()
  let resolve
  api.get.mockReturnValueOnce(new Promise((r) => (resolve = r)))
  const pending = nav.checkEpisodeNavigation()
  const ready = nav.navigationReady()
  expect(nav.checkEpisodeNavigation()).toBe(pending)
  resolve({ data: { previous_episode: null, next_episode: { guid: 'second' } } })
  expect(await ready).toBe(true)
  await nav.checkEpisodeNavigation()
  nav.playNextEpisode()
  expect(nav.router.replace).toHaveBeenCalledWith({
    path: '/play/second',
    query: { type: 'episode' },
  })
  expect(api.get).toHaveBeenCalledTimes(1)
  expect(nav.hasPreviousEpisode.value).toBe(false)
})

it('ignores a stale end signal even if the same episode was opened again', async () => {
  const nav = navigation()
  let resolve
  api.get.mockReturnValueOnce(new Promise((r) => (resolve = r)))
  void nav.checkEpisodeNavigation()
  const ready = nav.navigationReady()
  nav.uuid.value = 'second'
  nav.uuid.value = 'first'
  expect(api.get.mock.calls[0][1].signal.aborted).toBe(true)
  resolve({ data: { next_episode: { guid: 'stale' } } })
  expect(await ready).toBe(false)
  expect(nav.nextEpisodeData.value).toBeNull()
})

it('supports older servers and never probes alternative routes after permission denial', async () => {
  const nav = navigation()
  api.get.mockRejectedValueOnce({ response: { status: 403 } })
  await nav.checkEpisodeNavigation()
  expect(api.get).toHaveBeenCalledTimes(1)
  api.get
    .mockRejectedValueOnce({ response: { status: 404 } })
    .mockResolvedValueOnce({ data: { previous_episode: null } })
    .mockResolvedValueOnce({ data: { next_episode: { guid: 'legacy' } } })
  await nav.checkEpisodeNavigation()
  expect(nav.nextEpisodeData.value.guid).toBe('legacy')
})
