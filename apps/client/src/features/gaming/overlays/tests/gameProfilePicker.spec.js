import { mount } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import GameProfilePicker from 'src/features/gaming/overlays/GameProfilePicker.vue'
import { useGameControlProfile } from 'src/features/gaming/controllers/useGameLayout'
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

it('switches named layouts, prevents duplicate copies and confirms deletion', async () => {
  localStorage.clear()
  const { layouts, selectProfile } = useGameControlProfile('wow')
  selectProfile(true)
  const view = mount(GameProfilePicker, { props: { layouts } })
  const click = (key) => view.get('[aria-label="playPage.profile' + key + '"]').trigger('click')
  const submit = () => view.get('form').trigger('submit')
  await click('Rename')
  await view.get('input').setValue('Tank')
  await submit()
  await click('Copy')
  await view.get('input').setValue('tank')
  expect(view.get('[type=submit]').element.disabled).toBe(true)
  await view.get('input').setValue('Heiler')
  await submit()
  expect(view.findAll('option').map((o) => o.text())).toEqual(['Tank', 'Heiler'])
  expect(view.get('select').element.value).toBe('1')
  await view.get('select').setValue('0')
  expect(view.find('[aria-label="playPage.profileDelete"]').exists()).toBe(false)
  await view.get('select').setValue('1')
  await click('Delete')
  expect(layouts.game.value.list).toHaveLength(2)
  await submit()
  expect(view.get('option').text()).toBe('Tank')
  expect(view.findAll('option')).toHaveLength(1)
  view.unmount()
  localStorage.clear()
})
