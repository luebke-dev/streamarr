import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import { QBtn, QSlider } from 'quasar'
import TouchCameraSettings from 'src/features/gaming/controllers/TouchCameraSettings.vue'

it('offers fine adjustments and quick sensitivity presets only in swipe mode', async () => {
  const view = mount(TouchCameraSettings, {
    props: { modelValue: 'swipe', speed: 1 },
    global: { mocks: { $t: (key) => key } },
  })
  const slider = view.getComponent(QSlider)
  expect(slider.props()).toMatchObject({ min: 0.25, max: 10, step: 0.05 })
  slider.vm.$emit('update:modelValue', 4.25)
  const buttons = view.findAllComponents(QBtn)
  expect(buttons.map((b) => b.props('label'))).toEqual(['1×', '3×', '6×', '10×'])
  await buttons.at(-1).trigger('click')
  expect(view.emitted('update:speed')).toEqual([[4.25], [10]])
  await view.setProps({ modelValue: 'stick' })
  expect(view.findComponent(QSlider).exists()).toBe(false)
  view.unmount()
})
