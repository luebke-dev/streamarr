import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import { QCheckbox, QIcon, QInput, QSeparator, QToggle } from 'quasar'
import de from 'src/i18n/de-DE'
import FavoriteCleanupSettings from '../FavoriteCleanupSettings.vue'

function render(modelValue) {
  const wrapper = mount(FavoriteCleanupSettings, {
    props: {
      modelValue,
      'onUpdate:modelValue': (value) => wrapper.setProps({ modelValue: value }),
    },
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
      components: { QCheckbox, QIcon, QInput, QSeparator, QToggle },
    },
  })
  return wrapper
}

it('opts in per library without mutating the saved settings or weakening the default', async () => {
  const initial = Object.freeze({ days: 0, include_manual: false, require_release: true })
  const wrapper = render(initial)
  try {
    expect(wrapper.find('input[type="number"]').exists()).toBe(false)
    await wrapper.getComponent(QToggle).trigger('click')
    expect(wrapper.props('modelValue')).toEqual({ ...initial, days: 30 })
    expect(wrapper.text()).toContain('erneut herunterladbar')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    const [verify, manual] = wrapper.findAllComponents(QCheckbox)
    await manual.trigger('click')
    await wrapper.get('input[type="number"]').setValue('12')
    expect(wrapper.props('modelValue')).toEqual({
      days: 12,
      include_manual: true,
      require_release: true,
    })
    await verify.trigger('click')
    expect(wrapper.get('[role="alert"]').text()).toContain('endgültig')
    await wrapper.getComponent(QToggle).trigger('click')
    expect(wrapper.props('modelValue')).toEqual(initial)
    expect(wrapper.find('input[type="number"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

it('rejects invalid grace periods and honors an external reset', async () => {
  const original = { days: 7, include_manual: true, require_release: false }
  const wrapper = render(original)
  try {
    const field = wrapper.getComponent(QInput)
    for (const invalid of ['', '0', '-1', '1.2', '3651']) {
      await wrapper.get('input[type="number"]').setValue(invalid)
      expect(await field.vm.validate()).toBe(false)
    }
    await wrapper.setProps({ modelValue: original })
    expect(wrapper.get('input[type="number"]').element.value).toBe('7')
    expect(await field.vm.validate()).toBe(true)
  } finally {
    wrapper.unmount()
  }
})
