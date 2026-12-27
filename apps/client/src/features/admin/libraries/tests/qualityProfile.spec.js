import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import { QInput } from 'quasar'
import de from 'src/i18n/de-DE'
import en from 'src/i18n/en-US'
import QualityProfilePanel from '../QualityProfilePanel.vue'
import { completeProfile, qualityTarget } from '../qualityProfile'

it('keeps the existing order and disables missing rungs until an admin selects them', () => {
  const saved = { items: [{ id: 'flac', allowed: true }], cutoff: 'flac' }
  const draft = completeProfile(saved, [{ id: 'mp3' }, { id: 'flac' }])
  expect(draft.items).toEqual([...saved.items, { id: 'mp3', allowed: false }])
  expect(saved.items).toHaveLength(1)
  expect(qualityTarget(draft).target).toBe('flac')
})

it('uses the highest enabled rung if the selected target is disabled', () => {
  const profile = {
    cutoff: 'web',
    items: [
      { id: 'sd', allowed: true },
      { id: 'web', allowed: false },
      { id: 'hd', allowed: true },
    ],
  }
  expect(qualityTarget(profile).target).toBe('hd')
  expect(qualityTarget({ items: [] })).toEqual({ allowed: [], target: null })
})

it('translates format fields in place and preserves an unsaved score and the A|B expression', async () => {
  const i18n = createI18n({ legacy: false, locale: 'en', messages: { de, en } })
  const view = mount(QualityProfilePanel, {
    props: { profile: { formats: [{ contains: 'HDR|DV' }] }, qualities: [] },
    global: { plugins: [i18n] },
  })
  try {
    const field = (label) =>
      view.findAllComponents(QInput).find((input) => input.props('label') === label)
    expect(field('Contains (A|B)').props('modelValue')).toBe('HDR|DV')
    field('Minimum score').vm.$emit('update:modelValue', 55)
    i18n.global.locale.value = 'de'
    await nextTick()
    expect(field('Mindestpunkte').props('modelValue')).toBe(55)
    expect(field('Enthält (A|B)').props('modelValue')).toBe('HDR|DV')
    expect(view.text()).toContain('Formate und Wartezeiten')
  } finally {
    view.unmount()
  }
})
