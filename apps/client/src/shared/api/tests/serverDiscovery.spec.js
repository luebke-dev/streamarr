import { afterEach, expect, it, vi } from 'vitest'
import axios from 'axios'
import { hasLocalServer } from 'src/shared/api/serverDiscovery'

afterEach(() => vi.restoreAllMocks())

it.each([
  ['application/json; charset=utf-8', true],
  ['text/html', false],
  [undefined, false],
])('recognizes the web server using %s even on a JSON error', async (contentType, found) => {
  const get = vi.spyOn(axios, 'get').mockResolvedValue({ headers: { 'content-type': contentType } })
  expect(await hasLocalServer()).toBe(found)
  const [url, config] = get.mock.calls[0]
  expect(url).toBe(window.location.origin + '/api/auth/status')
  expect(config.validateStatus(401)).toBe(true)
  expect(config.headers.Authorization).toBeUndefined()
})

it('allows manual server selection after a network error', async () => {
  vi.spyOn(axios, 'get').mockRejectedValue(new Error('offline'))
  expect(await hasLocalServer()).toBe(false)
})
