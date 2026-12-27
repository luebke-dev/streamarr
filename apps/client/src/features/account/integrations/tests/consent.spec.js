import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import ConsentPage from '../ConsentPage.vue'
import { checkedCallback, pairingCode } from '../consent'

const api = vi.hoisted(() => ({ post: vi.fn() }))
const router = vi.hoisted(() => ({ replace: vi.fn(), query: {} }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => ({ user: { email: 'player@example.org' } }),
}))
vi.mock('vue-router', () => ({ useRouter: () => router, useRoute: () => router }))

const code = 'HXCV-92KL'
const home = {
  kind: 'home_assistant',
  name: 'Home Assistant',
  server: 'https://media.example.org',
  required: ['catalog', 'activity'],
  scopes: ['catalog', 'activity', 'control', 'game_status', 'game_start', 'game_end'],
  user_code: code,
}
const callback = 'http://127.0.0.1:3838/callback'
const pi = {
  name: 'Pi',
  kind: 'mcp',
  server: home.server,
  required: ['catalog'],
  scopes: ['catalog', 'activity', 'games', 'game_input'],
  redirect_uri: callback,
}
let page
async function show(request = code) {
  router.query = { request }
  page = mount(ConsentPage, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: { QPage: { template: '<main><slot /></main>' } },
    },
  })
  await flushPromises()
}
const checked = () =>
  page.findAll('[role=checkbox]').map((node) => node.attributes('aria-checked') === 'true')
const toggle = (index) => page.findAll('[role=checkbox]')[index].trigger('click')
async function decide(allow = true) {
  await page.findAll('.actions button')[Number(allow)].trigger('click')
  await flushPromises()
}

beforeEach(() => vi.resetAllMocks())
afterEach(() => page?.unmount())

it('shows the signed-in user and pairing code, never preselects control and keeps ending separate from launching', async () => {
  api.post
    .mockResolvedValueOnce({ data: home })
    .mockResolvedValueOnce({ data: { redirect_uri: null } })
  await show()
  expect(page.text()).toContain('player@example.org')
  expect(page.text()).toContain(code)
  expect(api.post.mock.calls).toEqual([['/api/integrations/consent', { request: code }]])
  expect(checked()).toEqual([false, false, false, false])
  await toggle(3)
  expect(checked()).toEqual([false, true, false, true])
  await toggle(1)
  expect(checked()).toEqual([false, false, false, false])
  await toggle(2)
  expect(checked()).toEqual([false, true, true, false])
  await decide()
  expect(api.post).toHaveBeenLastCalledWith('/api/integrations/decision', {
    request: code,
    approve: true,
    scopes: ['catalog', 'activity', 'game_status', 'game_start'],
  })
  expect(page.text()).toContain(de.integrations.approved)
  expect(page.find('.actions').exists()).toBe(false)
})

it('sends an empty grant on denial and never redirects a device flow', async () => {
  api.post
    .mockResolvedValueOnce({ data: home })
    .mockResolvedValueOnce({ data: { redirect_uri: callback } })
  await show()
  await toggle(0)
  await decide(false)
  expect(api.post).toHaveBeenLastCalledWith('/api/integrations/decision', {
    request: code,
    approve: false,
    scopes: [],
  })
  expect(page.text()).toContain(de.integrations.declined)
})

it('shows the callback before consent and rejects an unexpected redirect target', async () => {
  api.post
    .mockResolvedValueOnce({ data: pi })
    .mockResolvedValueOnce({ data: { redirect_uri: callback + '-other?code=test' } })
  await show('browser-request')
  expect(page.text()).toContain(callback)
  expect(page.text()).toContain(de.integrations.checkMcp)
  expect(checked()).toEqual([false, false, false])
  await toggle(2)
  await decide()
  expect(api.post).toHaveBeenLastCalledWith('/api/integrations/decision', {
    request: 'browser-request',
    approve: true,
    scopes: ['catalog', 'game_input'],
  })
  expect(page.get('[role=alert]').text()).toContain(de.integrations.invalidCallback)
})

it('checks a manually entered device code before offering permissions', async () => {
  await show(null)
  await page.get('input').setValue(' hxcv 92kl')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(router.replace).toHaveBeenCalledWith({
    path: '/integrations/authorize',
    query: { request: code },
  })
  expect(api.post).not.toHaveBeenCalled()
  expect(pairingCode('123')).toBeNull()
})

it('does not present consent options for disabled or expired grants', async () => {
  api.post.mockRejectedValueOnce({ response: { status: 403 } })
  await show('disabled-request')
  expect(page.get('[role=alert]').text()).toBe(de.integrations.blocked)
  expect(page.find('.actions').exists()).toBe(false)
})

it('will only return to the exact loopback callback shown to the user', () => {
  const address = callback + '?code=test&state=state'
  expect(checkedCallback(address, callback)).toBe(address)
  for (const other of [
    'https://example.org',
    'http://localhost:9001',
    'http://127.0.0.1:8181',
    callback + '/next',
    address + '#malformed',
  ]) {
    expect(checkedCallback(other, callback)).toBeNull()
  }
  expect(checkedCallback('https://example.org/cb?code=test', 'https://example.org/cb')).toBeNull()
})
