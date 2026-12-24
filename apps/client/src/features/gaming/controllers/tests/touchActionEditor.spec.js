import { mount } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import TouchActionEditor from 'src/features/gaming/controllers/TouchActionEditor.vue'
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
it('changes one slot to a controller action and preserves existing keyboard combinations', async () => {
  const item = {
    name: 'WoW',
    items: [
      { name: 'Heal', code: 'KeyH', mods: ['ControlLeft'] },
      { code: 'Digit2', mods: ['ShiftLeft'] },
    ],
  }
  const view = mount(TouchActionEditor, { props: { item, radial: true } })
  const row = view.findAll('.binding')[1]
  await row.get('[aria-label="playPage.actionInput"]').setValue('pad')
  expect(row.find('.mods').exists()).toBe(false)
  const key = row.get('[aria-label="playPage.actionKey"]')
  expect(key.findAll('option')).toHaveLength(16)
  await key.setValue('Pad5')
  await view.get('form').trigger('submit')
  const result = view.emitted('save')[0][0]
  expect(result.items[0]).toEqual(item.items[0])
  expect(result.items[1]).toEqual({ code: 'Pad5', mods: [] })
  expect(item.items[1].code).toBe('Digit2')
  view.unmount()
})

it('builds and edits a standalone LT + X controller shortcut', async () => {
  const view = mount(TouchActionEditor)
  await view.get('[aria-label="playPage.actionInput"]').setValue('pad')
  await view.get('[aria-label="playPage.actionKey"]').setValue('Pad6')
  const add = view.get('[aria-label="playPage.addPadKey"]')
  await add.setValue('Pad2')
  expect(view.findAll('.combo button').map((b) => b.text())).toEqual(['LT ×', 'X ×'])
  await view.get('form').trigger('submit')
  expect(view.emitted('save')[0][0].items[0]).toMatchObject({ code: 'Pad2', mods: ['Pad6'] })
  await view.findAll('.combo button')[0].trigger('click')
  await view.get('form').trigger('submit')
  expect(view.emitted('save')[1][0].items[0]).toMatchObject({ code: 'Pad2', mods: [] })
  view.unmount()
})

it('saves an optional repeat interval per slot and rejects zero', async () => {
  const view = mount(TouchActionEditor, { props: { radial: true } })
  const row = view.findAll('.binding')[1]
  await row.get('input[type=checkbox]').setValue(true)
  const field = row.get('input[type=number]')
  await field.setValue('0')
  await view.get('form').trigger('submit')
  expect(view.emitted('save')).toBeUndefined()
  await field.setValue('1.25')
  await view.get('form').trigger('submit')
  const result = view.emitted('save')[0][0]
  expect(result.items.map((x) => x.repeatSeconds)).toEqual([undefined, 1.25, undefined, undefined])
  await row.get('input[type=checkbox]').setValue(false)
  await view.get('form').trigger('submit')
  expect(view.emitted('save')[1][0].items[1].repeatSeconds).toBeUndefined()
  view.unmount()
})

it('persists an icon and independent intervals on one button, without creating a wheel', async () => {
  const view = mount(TouchActionEditor)
  await view.get('button[aria-label="sword"]').trigger('click')
  const add = view.findAll('button').find((b) => b.text().includes('playPage.addRepeat'))
  await add.trigger('click')
  const inputs = view.findAll('.binding input[type=number]')
  const gap = view.get('.script-gap input')
  expect(gap.element.value).toBe('1')
  await gap.setValue('1.5')
  expect(inputs).toHaveLength(2)
  await inputs[0].setValue('30')
  await inputs[1].setValue('10')
  await view.get('form').trigger('submit')
  const { items, icon, script } = view.emitted('save')[0][0]
  expect(items.map((i) => i.repeatSeconds)).toEqual([30, 10])
  expect(script).toBe(true)
  expect(view.emitted('save')[0][0].gapSeconds).toBe(1.5)
  expect(icon).toBe('sword')
  view.unmount()
})
