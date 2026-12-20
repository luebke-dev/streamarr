import { expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { usePosterSource } from 'src/composables/usePosterSource'

const get = vi.hoisted(() => vi.fn())
vi.mock('boot/axios', () => ({ api: { get } }))
vi.mock('src/utils/authStorage', () => ({
  getServerUrl: () => 'https://server.example',
  getAccessToken: () => 'test',
}))

it('loads native server posters with auth and releases them on media change', async () => {
  const scope = effectScope()
  const path = ref('/api/overlays/serve/show?target=POSTER')
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', { createObjectURL: () => 'blob:poster', revokeObjectURL })
  try {
    get.mockResolvedValue({ data: new Blob(['image'], { type: 'image/jpeg' }) })
    const src = scope.run(() => usePosterSource(path))
    await flushPromises()
    expect(src.value).toBe('blob:poster')
    path.value = 'https://cdn.example/game.jpg'
    await flushPromises()
    expect(src.value).toBe(path.value)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:poster')
    expect(get).toHaveBeenCalledTimes(1)
  } finally {
    scope.stop()
    vi.unstubAllGlobals()
  }
})

it('coalesces reads, preserves other subscribers and cancels abandoned loads', async () => {
  get.mockReset().mockImplementation(() => new Promise(() => {}))
  const a = effectScope(),
    b = effectScope()
  const path = ref('/api/overlays/serve/one')
  a.run(() => usePosterSource(path))
  b.run(() => usePosterSource(path))
  expect(get).toHaveBeenCalledTimes(1)
  const { signal } = get.mock.calls[0][1]
  a.stop()
  expect(signal.aborted).toBe(false)
  b.stop()
  expect(signal.aborted).toBe(true)
})

it('routes public provider images through the server without an authenticated blob request', async () => {
  get.mockReset()
  const scope = effectScope()
  const img = 'https://images.igdb.com/igdb/image/upload/t_cover_big/test.jpg'
  const source = ref(img)
  const url = scope.run(() => usePosterSource(source))
  expect(url.value).toBe(
    'https://server.example/api/media/images/proxy?url=' + encodeURIComponent(img),
  )
  source.value = 'data:image/jpeg;base64,abc'
  await flushPromises()
  expect(url.value).toBe(source.value)
  expect(get).not.toHaveBeenCalled()
  scope.stop()
})

it('authenticates only matching API origins even for absolute native URLs', async () => {
  get.mockReset().mockResolvedValue({ data: new Blob(['ok'], { type: 'image/png' }) })
  const scope = effectScope()
  const source = ref('https://server.example/api/overlays/serve/one')
  const src = scope.run(() => usePosterSource(source))
  await flushPromises()
  expect(get).toHaveBeenCalledWith(
    '/api/overlays/serve/one',
    expect.objectContaining({ responseType: 'blob' }),
  )
  expect(src.value).toMatch(/^blob:/)
  source.value = 'https://server.example.test/api/overlays/serve/one'
  await flushPromises()
  expect(src.value).toBe(source.value)
  expect(get).toHaveBeenCalledTimes(1)
  scope.stop()
})
