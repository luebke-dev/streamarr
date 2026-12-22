import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import Devices from 'src/components/user-settings/DevicesSection.vue'
import { getMyDevices } from 'src/services/deviceService'

const events = vi.hoisted(() => new Map())
const auth = vi.hoisted(() => ({ qrLoginEnabled: true }))
vi.mock('src/stores/auth', () => ({ useAuthStore: () => auth }))
vi.mock('src/composables/useWebSocket', async () => {
  const { ref } = await import('vue')
  return {
    useWebSocket: () => ({
      isConnected: ref(true),
      onGlobalEvent: (k, f) => events.set(k, f),
      offGlobalEvent: (k) => events.delete(k),
    }),
  }
})
const offline = vi.hoisted(() => ({
  fetchDeviceOfflineItems: vi.fn(async () => ({ items: [] })),
  fetchManifest: vi.fn(async () => ({ items: [] })),
  statusOrder: [],
}))
vi.mock('src/stores/offline', () => ({ useOfflineStore: () => offline }))
vi.mock('src/services/deviceService', () => ({ getMyDevices: vi.fn() }))
vi.mock('src/utils/deviceIdentity', () => ({ getStoredDeviceId: () => 'phone' }))
vi.mock('src/services/qrPairing', () => ({}))
function show() {
  return mount(Devices, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
    },
  })
}
it('pins this device, shows the QR scanner and loads only expanded offline details', async () => {
  getMyDevices.mockResolvedValue([
    { guid: 'a', name: 'Old', last_activity: '2025-01-03' },
    { guid: 'b', name: 'Pixel', device_id: 'phone' },
    { guid: 'c', name: 'TV', is_ws_connected: true },
    { guid: 'd', name: 'Laptop', last_activity: '2026-01-03' },
  ])
  const page = show()
  await flushPromises()
  expect(page.text()).toContain('Gerät per QR-Code anmelden')
  expect(page.findAll('.device-copy strong').map((d) => d.text())).toEqual([
    'Pixel',
    'TV',
    'Laptop',
    'Old',
  ])
  expect(offline.fetchManifest).not.toHaveBeenCalled()
  await page.find('.device-summary').trigger('click')
  await flushPromises()
  expect(offline.fetchManifest).toHaveBeenCalledExactlyOnceWith({ deviceGuid: 'b', force: true })
  expect(page.text()).toContain('Keine Offline-Einträge')
  page.unmount()
})
it('does not open the scanner on an unregistered server', async () => {
  getMyDevices.mockResolvedValue([])
  auth.qrLoginEnabled = false
  const page = show()
  await flushPromises()
  expect(page.text()).not.toContain('Gerät per QR-Code anmelden')
  expect(page.find('.scan-button').exists()).toBe(false)
  auth.qrLoginEnabled = true
  page.unmount()
})
it('keeps pairing available when the device list fails', async () => {
  getMyDevices.mockRejectedValueOnce(new Error('unavailable'))
  const page = show()
  await flushPromises()
  expect(page.text()).toContain('Fehler beim Laden der Geräte')
  expect(page.find('.scan-button').exists()).toBe(true)
  page.unmount()
})

it('updates current playback without polling and releases its listeners', async () => {
  getMyDevices.mockResolvedValue([{ guid: 'b', device_id: 'phone', is_ws_connected: true }])
  const page = show()
  await flushPromises()
  events.get('device_playback')({
    device_id: 'phone',
    is_playing: true,
    media_title: 'Example',
    position_seconds: 45,
    duration_seconds: 90,
  })
  await flushPromises()
  expect(page.find('.playing').text()).toContain('Example')
  expect(page.find('.playing').text()).toContain('50%')
  page.unmount()
  expect(events.has('device_playback')).toBe(false)
})
