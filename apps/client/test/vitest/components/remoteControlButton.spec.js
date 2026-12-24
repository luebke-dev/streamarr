import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'
import RemoteControlButton from 'src/components/RemoteControlButton.vue'
import { getMyDevices, discoverCastTargets } from 'src/services/mediaComponentsService'

const auth = reactive({ user: { guid: 'user' }, deviceId: 'phone' })
const remote = { targetDevice: null, setTargetDevice: vi.fn(), clearTargetDevice: vi.fn() }
const ws = {
  onGlobalEvent: vi.fn(),
  offGlobalEvent: vi.fn(),
  onReconnected: vi.fn(),
  offReconnected: vi.fn(),
  isConnected: { value: true },
}
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => ws }))
vi.mock('src/platform/authStorage', () => ({
  getConfiguredServerUrl: () => 'https://example.test',
}))
vi.mock('src/services/mediaComponentsService', () => ({
  getMyDevices: vi.fn(),
  discoverCastTargets: vi.fn(),
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
vi.mock('stores/remoteControl', () => ({ useRemoteControlStore: () => remote }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
const desktop = { name: 'PC', guid: 'pc', device_id: 'pc', user_id: 'user', is_ws_connected: true }
const cast = { name: 'TV', id: 'tv', protocol: 'chromecast', enabled: true }
let button
function show() {
  button = mount(RemoteControlButton, {
    global: {
      stubs: { QMenu: { name: 'QMenu', template: '<div><slot /></div>' } },
      mocks: { $t: (key) => key },
    },
  })
  return button
}
async function open() {
  button.getComponent({ name: 'QMenu' }).vm.$emit('before-show')
  await flushPromises()
}
beforeEach(() => {
  vi.resetAllMocks()
  auth.user = { guid: 'user' }
  getMyDevices.mockResolvedValue({
    items: [
      desktop,
      { ...desktop, device_id: 'phone', name: 'self' },
      { ...desktop, user_id: 'other', name: 'other' },
    ],
  })
})
afterEach(() => button?.unmount())

it('makes a known device selectable before multicast discovery returns and reuses the result', async () => {
  const discovery = Promise.withResolvers()
  discoverCastTargets.mockReturnValue(discovery.promise)
  const picker = show()
  await flushPromises()
  expect(discoverCastTargets).not.toHaveBeenCalled()
  await open()
  expect(getMyDevices).toHaveBeenCalledOnce()
  expect(picker.text()).toContain('PC')
  expect(picker.text()).not.toContain('self')
  expect(picker.text()).not.toContain('other')
  expect(picker.text()).not.toContain('remoteControl.loading')
  await picker
    .findAll('.q-item')
    .find((n) => n.text().includes('PC'))
    .trigger('click')
  expect(remote.setTargetDevice).toHaveBeenCalledWith(desktop)
  discovery.resolve({
    items: [cast, { ...cast, protocol: 'streamarr', id: 'pc', name: 'duplicate' }],
  })
  await flushPromises()
  expect(picker.text()).toContain('TV')
  expect(picker.text()).not.toContain('duplicate')
  await open()
  expect(discoverCastTargets).toHaveBeenCalledOnce()
  expect(getMyDevices).toHaveBeenCalledOnce()
})

it('keeps Cast results usable when the device response is late or missing', async () => {
  const lookup = Promise.withResolvers()
  getMyDevices.mockReturnValue(lookup.promise)
  discoverCastTargets.mockResolvedValue({ items: [cast] })
  const picker = show()
  await open()
  expect(picker.text()).toContain('TV')
  lookup.reject(new Error('offline'))
  await flushPromises()
  expect(picker.text()).not.toContain('remoteControl.loadError')
  expect(picker.text()).toContain('TV')
})

it('clears both sources on account change and ignores the previous discovery', async () => {
  const discovery = Promise.withResolvers()
  discoverCastTargets.mockReturnValue(discovery.promise)
  const picker = show()
  await open()
  const signal = discoverCastTargets.mock.calls[0][1]
  expect(picker.text()).toContain('PC')
  auth.user = { guid: 'new' }
  await nextTick()
  expect(signal.aborted).toBe(true)
  discovery.resolve({ items: [cast] })
  await flushPromises()
  expect(picker.text()).not.toContain('TV')
  expect(picker.text()).not.toContain('PC')
})
