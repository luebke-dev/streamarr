import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import en from 'src/i18n/en-US'
import { QBtnToggle, QSlider, QToggle, QSelect, QExpansionItem } from 'quasar'
import GameDeviceSettings from 'src/features/account/gaming/GameDeviceSettings.vue'
import DesktopStreamSettings from 'src/features/account/gaming/DesktopStreamSettings.vue'
import {
  gameProfile,
  readPreferences,
  writePreferences,
} from 'src/features/gaming/sessions/gamePreferences'

const android = vi.hoisted(() => vi.fn(() => true))
const desktop = vi.hoisted(() => vi.fn(() => false))
vi.mock('src/platform/runtime', () => ({ isAndroidApp: android, isDesktopApp: desktop }))
const auth = vi.hoisted(() => ({
  fetchGamingPreferences: vi.fn(async () => ({ keyboard_layout: 'de', mouse_speed: 1.5 })),
  updateGamingPreferences: vi.fn(async (prefs) => prefs),
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))

function mountDevice(component = GameDeviceSettings) {
  const i18n = createI18n({ legacy: false, locale: 'en', messages: { de, en } })
  return mount(component, { global: { plugins: [i18n] } })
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
  const view = mountDevice(DesktopStreamSettings)
  await flushPromises()
  const groups = view.findAllComponents(QExpansionItem)
  expect(groups.map((g) => g.props('label'))).toEqual([
    en.settings.gameQuality,
    en.settings.gameDisplay,
    en.player.audio,
    en.settings.keyboardAndMouse,
    en.settings.controller,
    en.desktopGame.shortcuts,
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
  choose(en.settings.keyboardLayout, 'gb')
  await flushPromises()
  expect(auth.updateGamingPreferences).toHaveBeenCalledWith(
    expect.objectContaining({ keyboard_layout: 'gb', mouse_speed: 1.5 }),
  )
  expect(readPreferences()).toMatchObject({ codec: 'hevc444', mouseSpeed: 1.5 })
  expect(groups[3].props('caption')).toContain('English (UK)')
  const rumble = view
    .findAllComponents(QToggle)
    .find((field) => field.props('label') === en.settings.padRumble)
  rumble.vm.$emit('update:modelValue', false)
  await nextTick()
  expect(readPreferences().rumble).toBe(false)
  choose(en.desktopShortcuts.controls, 'KeyP')
  await nextTick()
  expect(readPreferences().shortcuts).toMatchObject({ controls: 'KeyP', picker: 'KeyM' })
  view.vm.$i18n.locale = 'de'
  await nextTick()
  expect(groups[5].props('label')).toBe('Tastenkürzel im Spiel')
  expect(rumble.props('label')).toBe('Controller-Vibration')
  expect(
    view
      .findAllComponents(QSelect)
      .find((field) => field.props('label') === de.desktopShortcuts.controls)
      .props('modelValue'),
  ).toBe('KeyP')
  expect(view.text()).not.toContain('desktopShortcuts.')
  view.unmount()
})

it('restores the saved keyboard layout if changing it failed', async () => {
  const view = mountDevice()
  await flushPromises()
  auth.updateGamingPreferences.mockRejectedValueOnce(new Error('offline'))
  const field = view
    .findAllComponents(QSelect)
    .find((f) => f.props('label') === en.settings.keyboardLayout)
  field.vm.$emit('update:modelValue', 'fr')
  await flushPromises()
  expect(field.props('modelValue')).toBe('de')
  expect(view.get('[role="alert"]').text()).toContain(en.settings.gameSaveError)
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
    .find((t) => t.props('label') === en.settings.gameAutoRate)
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
    .find((t) => t.props('label') === en.settings.padRumble)
  rumble.vm.$emit('update:modelValue', false)
  await nextTick()
  expect(readPreferences()).toMatchObject({ rumble: false, bitrate: 0, touchScale: 75 })
  view.unmount()
})

it('merges desktop profile changes with newer touch, audio and network settings', async () => {
  android.mockReturnValue(false)
  desktop.mockReturnValue(true)
  const view = mountDevice(DesktopStreamSettings)
  await flushPromises()
  const network = view.findComponent(QBtnToggle)
  network.vm.$emit('update:modelValue', 'wifi')
  await nextTick()
  const wifi = { fps: 90, bitrate: 17, adaptive: false }
  const cellular = { fps: 30, bitrate: 6, adaptive: true }
  writePreferences({
    ...readPreferences(),
    touchScale: 68,
    pipVideoVolume: 42,
    networkProfiles: { wifi, cellular },
  })
  const field = view
    .findAllComponents(QSelect)
    .find((field) => field.props('options').some((option) => option.label === '120 FPS'))
  field.vm.$emit('update:modelValue', 120)
  await nextTick()
  expect(readPreferences()).toMatchObject({
    fps: 60,
    touchScale: 68,
    pipVideoVolume: 42,
    networkProfiles: { wifi: { ...wifi, fps: 120 }, cellular },
  })
  view.unmount()
})

it('limits a desktop reset to its own controls and leaves other device and game layouts intact', async () => {
  android.mockReturnValue(false)
  desktop.mockReturnValue(true)
  const other = {
    touchScale: 81,
    gameVolume: 38,
    deadzone: 0.23,
    mouseSpeed: 1.5,
    gameQuality: { separate: { fps: 30 } },
    touchLayout: { a: { x: 25 } },
    custom: 'retained',
  }
  writePreferences({
    ...other,
    fps: 120,
    fullscreen: false,
    shortcuts: { mute: 'KeyW' },
    networkProfiles: { wifi: { fps: 40 } },
  })
  const view = mountDevice(DesktopStreamSettings)
  await flushPromises()
  await view
    .findAll('button')
    .find((button) => button.text() === en.common.reset)
    .trigger('click')
  expect(readPreferences()).toMatchObject({ ...other, fps: 60, fullscreen: true })
  expect(readPreferences().shortcuts || {}).toEqual({})
  expect(readPreferences().networkProfiles || {}).toEqual({})
  view.unmount()
})

it('reports storage errors on Android and keeps showing only saved values', async () => {
  const view = mountDevice()
  await flushPromises()
  const fps = view.findAllComponents(QSlider)[0]
  const before = fps.props('modelValue')
  const store = vi.spyOn(localStorage, 'setItem').mockImplementationOnce(() => {
    throw new Error('Storage unavailable')
  })
  try {
    fps.vm.$emit('update:modelValue', 45)
    await nextTick()
    expect(view.get('[role="alert"]').text()).toContain(en.settings.gameSaveError)
    expect(fps.props('modelValue')).toBe(before)
    fps.vm.$emit('update:modelValue', 50)
    await nextTick()
    expect(view.find('[role="alert"]').exists()).toBe(false)
    expect(fps.props('modelValue')).toBe(50)
  } finally {
    store.mockRestore()
    view.unmount()
  }
})

it.each([true, false])('sets the hero rate separately from gameplay on desktop=%s', async (pc) => {
  android.mockReturnValue(!pc)
  desktop.mockReturnValue(pc)
  writePreferences({ fps: 90, networkProfiles: { wifi: { fps: 120 } } })
  const view = mountDevice(pc ? DesktopStreamSettings : GameDeviceSettings)
  await flushPromises()
  const field = view
    .findAllComponents(QSelect)
    .find((f) => f.props('label') === en.settings.gameHeroRate)
  expect(field.props('modelValue')).toBe(0)
  expect(field.props('options').map((x) => x.value)).toEqual([0, 6, 12, 15, 24, 30])
  field.vm.$emit('update:modelValue', 24)
  await nextTick()
  expect(readPreferences()).toMatchObject({
    heroFps: 24,
    fps: 90,
    networkProfiles: { wifi: { fps: 120 } },
  })
  view.unmount()
})
