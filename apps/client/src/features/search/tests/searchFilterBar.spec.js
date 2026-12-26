import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { QSelect, QChip, QInput, QExpansionItem, QTooltip, QSlideTransition } from 'quasar'
import SearchFilterBar from 'src/features/search/SearchFilterBar.vue'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

function render(modelValue) {
  return mount(SearchFilterBar, {
    props: { modelValue, genreOptions: [{ value: 1, label: 'Action' }] },
    global: {
      mocks: { $t: (key) => key },
      components: { QSelect, QChip, QInput, QExpansionItem, QTooltip, QSlideTransition },
    },
  })
}

it('shows selected genres only once when expanded', async () => {
  const view = render({ genre_ids: [1], platform_ids: [], sort_by: 'title', media_type: 'MOVIES' })
  expect(view.get('.active-filter-strip').text()).toContain('Action')
  expect(view.findAllComponents(QSelect)).toHaveLength(0)
  await view.setProps({ expanded: true })
  expect(view.find('.active-filter-strip').exists()).toBe(false)
  expect(view.findAll('.filter-panel .q-chip')).toHaveLength(1)
  await view.setProps({ expanded: false })
  expect(view.get('.active-filter-strip').text()).toContain('Action')
  view.unmount()
})

it('uses legacy IDs when multi-selects are empty and only summarizes collapsed groups', async () => {
  const view = render({
    genre_id: 1,
    genre_ids: [],
    platform_ids: [],
    is_played: 'true',
    exclude_years: [1990],
  })
  await view.setProps({ expanded: true })
  expect(view.findComponent(QSelect).props('modelValue')).toEqual([1])
  expect(view.findAll('.active-filter-strip .q-chip')).toHaveLength(2)
  const [advanced, exclusions] = view.findAllComponents(QExpansionItem)
  await advanced.get('.q-item').trigger('click')
  expect(view.findAll('.active-filter-strip .q-chip')).toHaveLength(1)
  await exclusions.get('.q-item').trigger('click')
  expect(view.find('.active-filter-strip').exists()).toBe(false)
  view.unmount()
})
