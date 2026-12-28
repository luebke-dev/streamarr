import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { computed, effectScope, ref } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { useHeroScene } from '../useHeroScene'
import { scenePreviewPath } from 'src/features/remote-control/playbackScene'

const api = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: { guid: 'owner' } }) }))
vi.mock('src/platform/authStorage', () => ({
  getConfiguredServerUrl: () => 'https://local.example',
}))
vi.mock('src/features/gaming/sessions/gameFeed', () => ({
  useGameFeed: (mode) => ({ sessions: computed(mode) }),
}))
vi.mock('../../home/useActivePlayback', () => ({
  useActivePlayback: () => ({
    sources,
    sceneFor(id) {
      return { path: '/scene/' + id, position: sources.value.get(id)[0].position }
    },
  }),
}))

const first = '00000000-0000-0000-0000-000000000001'
const second = '00000000-0000-0000-0000-000000000002'
const title = '00000000-0000-0000-0000-000000000003'
const sources = ref(new Map())
const visible = ref(false)
const detail = ref(title)
const settings = { hero: 'live', card: 'still', interval: 30 }
const response = { data: { [first]: { scene_preview: settings } } }
let scope, path

beforeEach(() => {
  visible.value = false
  sources.value = new Map([[first, [{ kind: 'episode', position: 11 }]]])
  detail.value = title
  scope = effectScope()
  api.post.mockReset().mockResolvedValue(response)
  path = scope.run(() => useHeroScene(() => detail.value, visible))
})
afterEach(() => scope.stop())

it('uses the same scene cell until the chosen interval and stops when hidden', async () => {
  expect(api.post).not.toHaveBeenCalled()
  visible.value = true
  await flushPromises()
  expect(api.post).toHaveBeenCalledWith(
    '/api/overlays/badges',
    [first],
    expect.objectContaining({ params: { preview_for: title } }),
  )
  const url = '/scene/' + first
  expect(path.value).toBe(url + '?cell=0&surface=hero')
  sources.value.get(first)[0].position = 59
  await flushPromises()
  expect(path.value).toBe(url + '?cell=1&surface=hero')
  expect(api.post).toHaveBeenCalledOnce()
  expect(scenePreviewPath({ path: url, position: 59 }, settings)).toBe(url)
  visible.value = false
  await flushPromises()
  expect(path.value).toBeNull()
})

it('freezes stills and does not pick between different active episodes', async () => {
  api.post.mockResolvedValueOnce({
    data: { [first]: { scene_preview: { ...settings, hero: 'still' } } },
  })
  visible.value = true
  await flushPromises()
  const url = '/scene/' + first + '?surface=hero'
  expect(path.value).toBe(url)
  sources.value.get(first)[0].position = 100
  await flushPromises()
  expect(path.value).toBe(url)
  api.post.mockResolvedValueOnce({
    data: { ...response.data, [second]: { scene_preview: settings } },
  })
  sources.value.set(second, [{ kind: 'episode', position: 26 }])
  await flushPromises()
  expect(path.value).toBeNull()
})

it('discards late results during navigation, and never looks up an audio-only session', async () => {
  let finish
  api.post.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  visible.value = true
  await flushPromises()
  api.post.mockResolvedValueOnce({ data: {} })
  detail.value = second
  await flushPromises()
  finish(response)
  await flushPromises()
  expect(path.value).toBeNull()
  sources.value = new Map([[second, [{ kind: 'song', position: 12 }]]])
  await flushPromises()
  expect(api.post).toHaveBeenCalledTimes(2)
})
