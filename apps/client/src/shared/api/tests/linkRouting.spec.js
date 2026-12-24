import { expect, it, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { notificationLink, refreshServerRoute, startLinkRouting } from 'src/shared/api/linkRouting'
import { getConfiguredServerUrl, getServerUrl, setServerUrl } from 'src/platform/authStorage'

it('learns an authenticated route, handles network changes and isolates servers', async () => {
  const local = 'https://home.internal'
  const remote = 'https://' + 'a'.repeat(32) + '.link.streamarr.luebke.dev'
  const network = Object.assign(new EventTarget(), { type: 'wifi' })
  Object.defineProperty(navigator, 'connection', { configurable: true, value: network })
  const fetch = vi.fn(async () => ({ ok: true, json: async () => 'Streamarr' }))
  vi.stubGlobal('fetch', fetch)
  const auth = reactive({ isLoggedIn: false, user: { guid: 'owner' } })
  const api = { get: vi.fn(async () => ({ config: { baseURL: local }, data: { url: remote } })) }
  setServerUrl(local)
  const retry = await startLinkRouting(api, auth)
  expect(api.get).not.toHaveBeenCalled()
  expect(notificationLink('owner')).toBe('')
  auth.isLoggedIn = true
  await nextTick()
  await vi.waitFor(() => expect(localStorage.getItem('streamarr:link:' + local)).toBe(remote))
  expect(notificationLink('owner')).toBe(remote)
  expect(notificationLink('other')).toBe('')
  // Native connectivity can move ahead of navigator.connection.
  await refreshServerRoute('cellular')
  expect(getServerUrl()).toBe(remote)
  await refreshServerRoute('wifi')
  expect(getServerUrl()).toBe(local)
  network.type = 'cellular'
  network.dispatchEvent(new Event('change'))
  expect(getServerUrl()).toBe(remote)
  expect(getConfiguredServerUrl()).toBe(local)
  network.type = 'wifi'
  fetch.mockRejectedValueOnce(new Error('foreign wifi'))
  network.dispatchEvent(new Event('change'))
  await new Promise((resolve) => setTimeout(resolve, 0))
  expect(getServerUrl()).toBe(remote)
  network.dispatchEvent(new Event('change'))
  await vi.waitFor(() => expect(getServerUrl()).toBe(local))
  expect(await retry(local)).toBe(false)
  fetch.mockRejectedValueOnce(new Error('network changed'))
  expect(await retry(local)).toBe(true)
  expect(getServerUrl()).toBe(remote)
  setServerUrl('https://other.internal')
  expect(notificationLink('owner')).toBe('')
  expect(await retry(local)).toBe(false)
  expect(getServerUrl()).toBe('https://other.internal')
  localStorage.setItem('streamarr:link:https://other.internal', remote + '.invalid')
  network.type = 'cellular'
  network.dispatchEvent(new Event('change'))
  expect(getServerUrl()).toBe('https://other.internal')
  vi.unstubAllGlobals()
})
