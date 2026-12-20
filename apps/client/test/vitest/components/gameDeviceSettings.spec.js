import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { QBtnToggle, QSlider, QToggle } from 'quasar'
import GameDeviceSettings from 'src/components/user-settings/GameDeviceSettings.vue'
import { gameProfile, readPreferences, writePreferences } from 'src/utils/gamePreferences'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
const android = vi.hoisted(() => vi.fn(() => true))
vi.mock('src/utils/desktopPlatform', () => ({ isAndroidApp: android }))

afterEach(() => {
  localStorage.clear()
  android.mockReturnValue(true)
})

it('edits the same per-network profiles used by the game and preserves other settings', async () => {
  const wifi = { bitrate: 0, fps: 120, adaptive: true }
  const cellular = { bitrate: 8, fps: 30, adaptive: false }
  writePreferences({ networkProfiles: { wifi, cellular } })
  const view = mount(GameDeviceSettings)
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
  const view = mount(GameDeviceSettings)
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
