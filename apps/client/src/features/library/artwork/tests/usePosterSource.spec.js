import { expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'

const get = vi.hoisted(() => vi.fn())
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn(), isTauri: () => true }))
vi.mock('src/shared/api/client', () => ({ api: { get } }))
vi.mock('src/platform/authStorage', () => ({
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

const overlayPath = '/api/overlays/serve/abcd-1234?target=BACKDROP'
const proxy = '/api/media/images/proxy?url=https%3A%2F%2Fimage.tmdb.org%2Foriginal.jpg'

it.each([proxy, '/api/media/abcd-1234/images/backdrop/content/abcd-1234-backdrop-123.jpg'])(
  'loads a desktop overlay cache miss once through %s',
  async (location) => {
    get
      .mockReset()
      .mockResolvedValueOnce({ status: 302, headers: { location } })
      .mockResolvedValueOnce({ data: new Blob(['ok'], { type: 'image/jpeg' }) })
    const scope = effectScope()
    const src = scope.run(() => usePosterSource(overlayPath))
    await flushPromises()
    const { validateStatus, signal } = get.mock.calls[0][1]
    expect(validateStatus(302)).toBe(true)
    expect(validateStatus(401)).toBe(false)
    expect(get).toHaveBeenNthCalledWith(2, location, { responseType: 'blob', signal })
    expect(src.value).toMatch(/^blob:/)
    scope.stop()
  },
)

it.each([
  'https://outside.example/image',
  '//outside.example',
  '/api/admin',
  '/api/media/dead/images/poster/content/test.jpg',
  undefined,
])('rejects unexpected overlay destinations %s', async (location) => {
  get.mockReset().mockResolvedValueOnce({ status: 302, headers: { location } })
  const scope = effectScope()
  const failed = vi.fn()
  scope.run(() => usePosterSource(overlayPath, failed))
  await flushPromises()
  expect(get).toHaveBeenCalledTimes(1)
  expect(failed).toHaveBeenCalledOnce()
  scope.stop()
})

it('resolves a 302 from the desktop shell through the Axios fetch adapter', async () => {
  const { default: axios } = await import('axios')
  const { shellFetch } = await import('src/platform/desktop/shellTransport')
  const { invoke } = await import('@tauri-apps/api/core')
  vi.mocked(invoke)
    .mockResolvedValueOnce({
      status: 302,
      status_text: 'Found',
      headers: [['Location', proxy]],
      body: '',
    })
    .mockResolvedValueOnce({
      status: 200,
      status_text: 'OK',
      headers: [['Content-Type', 'image/jpeg']],
      body_base64: '/9j/2Q==',
    })
  const client = axios.create({
    adapter: 'fetch',
    baseURL: 'https://server.example',
    env: { fetch: shellFetch },
  })
  get.mockReset().mockImplementation((...args) => client.get(...args))
  const scope = effectScope()
  try {
    const src = scope.run(() => usePosterSource(overlayPath))
    await vi.waitFor(() => expect(src.value).toMatch(/^blob:/))
    expect(invoke.mock.calls.map(([, request]) => request.path)).toEqual([overlayPath, proxy])
  } finally {
    scope.stop()
  }
})
