import { afterEach, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { openController } from '../couchController'
import CouchControllerPage from '../CouchControllerPage.vue'
import PhoneGamepad from '../PhoneGamepad.vue'

const guest = {
  origin: 'https://guest.example.test:8443',
  id: 'aabbccdd00112233',
  ticket: 'join.example.test',
}
const auth = { user: null, isAuthenticated: false }
let server = ''
let page
vi.mock('vue-router', () => ({ useRouter: () => ({ back: vi.fn() }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
vi.mock('src/platform/authStorage', () => ({
  getConfiguredServerUrl: () => server,
  getServerUrl: () => server,
}))
vi.mock('../PhoneGamepad.vue', () => ({
  default: { template: '<div />', props: { temporary: Boolean, player: Number } },
}))

afterEach(() => {
  page?.unmount()
  vi.unstubAllGlobals()
})

it.each([
  ['fresh install', '', false],
  ['signed out on the host server', guest.origin, false],
  ['signed in on a different server', 'https://home.example.test', true],
  ['signed in on the host server', guest.origin, true],
])('waits for explicit guest consent and host approval on %s', async (_, origin, signedIn) => {
  const personal = signedIn && origin === guest.origin
  server = origin
  auth.user = signedIn ? { first_name: 'Local' } : null
  auth.isAuthenticated = signedIn
  const sockets = []
  vi.stubGlobal(
    'WebSocket',
    class {
      static OPEN = 1
      readyState = 1
      bufferedAmount = 0
      send = vi.fn()
      close = vi.fn()
      constructor(url, protocols) {
        sockets.push(Object.assign(this, { url, protocols }))
      }
    },
  )

  await openController(
    {
      push: () => {
        page = mount(CouchControllerPage)
      },
    },
    guest,
  )
  expect(page.get('.server').text()).toBe(guest.origin)
  const name = page.get('input')
  expect(name.element.value).toBe(personal ? 'Local' : '')
  expect(sockets).toHaveLength(0)
  await name.setValue('Nick')
  await page.get('form').trigger('submit')
  expect(sockets).toHaveLength(1)
  expect(sockets[0].url).toBe(
    'wss://guest.example.test:8443/api/coordinator-ws/' + guest.id + '/pad',
  )
  expect(sockets[0].protocols).toEqual(['coordinator', guest.ticket])
  sockets[0].onopen()
  expect(sockets[0].send).toHaveBeenCalledExactlyOnceWith('{"name":"Nick"}')
  sockets[0].onmessage({ data: '{"pin":"1234"}' })
  await nextTick()
  expect(page.get('.pin').text()).toBe('1234')
  expect(page.findComponent(PhoneGamepad).exists()).toBe(false)
  sockets[0].onmessage({
    data: JSON.stringify({ approved: { session_id: guest.id, ticket: 'pad.test.only', seat: 3 } }),
  })
  expect(sockets[1].protocols).toEqual(['coordinator', 'pad.test.only'])
  sockets[1].onmessage({ data: '{"player":3}' })
  await nextTick()
  expect(page.getComponent(PhoneGamepad).props()).toEqual({ temporary: !personal, player: 3 })
})
