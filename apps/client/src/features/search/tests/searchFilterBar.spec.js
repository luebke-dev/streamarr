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

it.each([
  ['list_guid', 'listPage.list', 'c4b03ca4-7336-4189-bcb6-69caea64df62'],
  ['for_you', 'recs.for_you', 'true'],
  ['has_trailer', 'trailersPage.title', 'true'],
])('keeps the %s scope readable and removable in the expanded panel', async (key, label, value) => {
  const view = render({ [key]: value, media_type: 'MOVIES' })
  await view.setProps({ expanded: true })
  await view.findComponent(QExpansionItem).get('.q-item').trigger('click')
  expect(view.get('.active-filter-strip .q-chip__content').text()).toBe(label)
  view.getComponent(QChip).vm.$emit('remove')
  expect(view.emitted('update:modelValue')[0][0]).toEqual({ [key]: null, media_type: 'MOVIES' })
  view.unmount()
})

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

it('offers incomplete favorites in the primary filters and clears a conflicting exclusion', async () => {
  const view = render({ is_favorite: 'false' })
  await view.setProps({ expanded: true })
  const field = view
    .findAllComponents(QSelect)
    .find((c) => c.props('label') === 'searchResultsPage.filterAvailability')
  expect(field.props('options')).toContainEqual({
    label: 'searchResultsPage.missingFavorites',
    value: 'missing_favorites',
  })
  field.vm.$emit('update:modelValue', 'missing_favorites')
  expect(view.emitted('update:modelValue').at(-1)[0]).toMatchObject({
    availability: 'missing_favorites',
    is_favorite: null,
  })
  view.unmount()
})
