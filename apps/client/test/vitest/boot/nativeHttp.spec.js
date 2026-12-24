import { afterEach, expect, it, vi } from 'vitest'

vi.mock('src/shared/session/auth', () => ({ useAuthStore: vi.fn() }))
vi.mock('src/platform/authStorage', () => ({
  isNativePlatform: () => true,
  getAccessToken: () => null,
  getServerUrl: () => 'https://streamarr.invalid',
}))

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
})

it('sends JSON through Capacitor on WebViews without Request.body', async () => {
  // These WebViews accept request bodies but have no body stream getter.
  const WebRequest = Request
  vi.stubGlobal(
    'Request',
    class {
      constructor(url, options) {
        const request = new WebRequest(url, options)
        this.url = request.url
        this.headers = request.headers
        this.method = request.method
      }
    },
  )
  const fetch = vi.fn(async () => new Response('{}', { status: 200 }))
  vi.stubGlobal('fetch', fetch)
  const { api } = await import('src/shared/api/client')
  const credentials = { email: 'user@example.org', password: 'test-only' }
  await api.post('/api/auth/local/login', credentials)

  expect(fetch).toHaveBeenCalledOnce()
  const [resource, options] = fetch.mock.calls[0]
  expect(options?.body).toBe(JSON.stringify(credentials))
  expect(resource).toBe('https://streamarr.invalid/api/auth/local/login')
  expect(options.method).toBe('POST')
  expect(new Headers(options.headers).get('X-Client-Platform')).toBe('native')
})
