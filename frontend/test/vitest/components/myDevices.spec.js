import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import Devices from 'src/components/user-settings/DevicesSection.vue'
import { getMyDevices } from 'src/services/deviceService'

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
it('keeps pairing available when the device list fails', async () => {
  getMyDevices.mockRejectedValueOnce(new Error('unavailable'))
  const page = show()
  await flushPromises()
  expect(page.text()).toContain('Fehler beim Laden der Geräte')
  expect(page.find('.scan-button').exists()).toBe(true)
  page.unmount()
})
