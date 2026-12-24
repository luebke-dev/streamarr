import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { QBtnToggle, QSlider, QToggle, QSelect, QExpansionItem } from 'quasar'
import GameDeviceSettings from 'src/components/user-settings/GameDeviceSettings.vue'
import DesktopStreamSettings from 'src/components/user-settings/DesktopStreamSettings.vue'
import {
  gameProfile,
  readPreferences,
  writePreferences,
} from 'src/features/gaming/sessions/gamePreferences'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key, locale: { value: 'en-US' } }) }))
const android = vi.hoisted(() => vi.fn(() => true))
const desktop = vi.hoisted(() => vi.fn(() => false))
vi.mock('src/platform/runtime', () => ({ isAndroidApp: android, isDesktopApp: desktop }))
const auth = vi.hoisted(() => ({
  fetchGamingPreferences: vi.fn(async () => ({ keyboard_layout: 'de', mouse_speed: 1.5 })),
  updateGamingPreferences: vi.fn(async (prefs) => prefs),
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))

function mountDevice() {
  return mount(GameDeviceSettings, { global: { mocks: { $t: (key) => key } } })
}

afterEach(() => {
  localStorage.clear()
  android.mockReturnValue(true)
  desktop.mockReturnValue(false)
  vi.clearAllMocks()
})

it('keeps desktop stream settings, shortcuts and shared controller options together', async () => {
  android.mockReturnValue(false)
  desktop.mockReturnValue(true)
  const view = mount(DesktopStreamSettings)
  await flushPromises()
  const groups = view.findAllComponents(QExpansionItem)
  expect(groups.map((g) => g.props('label'))).toEqual([
    'settings.gameQuality',
    'settings.gameDisplay',
    'Audio',
    'settings.keyboardAndMouse',
    'settings.controller',
    'In-game shortcuts',
  ])
  expect(groups[3].props('caption')).toContain('Deutsch')
  const choose = (label, value) =>
    view
      .findAllComponents(QSelect)
      .find((field) => field.props('label') === label)
      .vm.$emit('update:modelValue', value)
  choose('Codec', 'hevc444')
  await nextTick()
  const decoder = view
    .findAllComponents(QSelect)
    .find((field) => field.props('label') === 'Decoder')
  expect(decoder.props('disable')).toBe(true)
  expect(decoder.props('modelValue')).toBe('software')
  choose('settings.keyboardLayout', 'gb')
  await flushPromises()
  expect(auth.updateGamingPreferences).toHaveBeenCalledWith(
    expect.objectContaining({ keyboard_layout: 'gb', mouse_speed: 1.5 }),
  )
  expect(readPreferences()).toMatchObject({ codec: 'hevc444', mouseSpeed: 1.5 })
  expect(groups[3].props('caption')).toContain('English (UK)')
  view.unmount()
})

it('restores the saved keyboard layout if changing it failed', async () => {
  const view = mountDevice()
  await flushPromises()
  auth.updateGamingPreferences.mockRejectedValueOnce(new Error('offline'))
  const field = view
    .findAllComponents(QSelect)
    .find((f) => f.props('label') === 'settings.keyboardLayout')
  field.vm.$emit('update:modelValue', 'fr')
  await flushPromises()
  expect(field.props('modelValue')).toBe('de')
  expect(view.get('[role="alert"]').text()).toContain('settings.gameSaveError')
  view.unmount()
})

it('edits the same per-network profiles used by the game and preserves other settings', async () => {
  const wifi = { bitrate: 0, fps: 120, adaptive: true }
  const cellular = { bitrate: 8, fps: 30, adaptive: false }
  writePreferences({ networkProfiles: { wifi, cellular } })
  const view = mountDevice()
  const tabs = view.getComponent(QBtnToggle)
  tabs.vm.$emit('update:modelValue', 'cellular')
  await nextTick()
  const fps = view.findAllComponents(QSlider)[0]
  expect(fps.props('modelValue')).toBe(30)
  fps.vm.$emit('update:modelValue', 45)
  await nextTick()
  const auto = view
    .findAllComponents(QToggle)
    .find((t) => t.props('label') === 'settings.gameAutoRate')
  auto.vm.$emit('update:modelValue', true)
  await nextTick()
  expect(gameProfile(readPreferences(), 'cellular')).toEqual({ ...cellular, fps: 45, bitrate: 0 })
  expect(gameProfile(readPreferences(), 'wifi')).toEqual(wifi)
  tabs.vm.$emit('update:modelValue', 'wifi')
  await nextTick()
  expect(fps.props('modelValue')).toBe(120)
  view.unmount()
})

it('keeps automatic bitrate and layout edits when changing vibration in the browser', async () => {
  android.mockReturnValue(false)
  const view = mountDevice()
  expect(view.findComponent(QBtnToggle).exists()).toBe(false)
  writePreferences({ ...readPreferences(), touchScale: 75 })
  const rumble = view
    .findAllComponents(QToggle)
    .find((t) => t.props('label') === 'settings.padRumble')
  rumble.vm.$emit('update:modelValue', false)
  await nextTick()
  expect(readPreferences()).toMatchObject({ rumble: false, bitrate: 0, touchScale: 75 })
  view.unmount()
})
