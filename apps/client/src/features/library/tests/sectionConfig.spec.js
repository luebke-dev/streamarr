import { mount } from '@vue/test-utils'
import { QInput, QSelect } from 'quasar'
import { nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import SectionConfigDialog from '../sections/SectionConfigDialog.vue'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

let page
function edit(type, config = {}, mediaType = null) {
  page = mount(SectionConfigDialog, {
    props: {
      modelValue: true,
      section: type ? { section_type: type, config } : null,
      mediaType,
      libraries: [
        { type: 'GAMES', title: 'Games' },
        { type: 'MOVIES', title: 'Movies' },
      ],
    },
    global: {
      mocks: { $t: (key) => key },
      stubs: { QDialog: { template: '<div><slot /></div>' } },
    },
  })
}
afterEach(() => page?.unmount())

function field(name) {
  return [...page.findAllComponents(QSelect), ...page.findAllComponents(QInput)].find(
    (input) => input.props('label') === 'pageLayouts.' + name,
  )
}
async function change(name, value) {
  field(name).vm.$emit('update:modelValue', value)
  await nextTick()
}

it.each([
  ['latest_items', 'maxItems', 'max_items', 100, {}],
  ['trailers', 'maxItems', 'max_items', 100, {}],
  ['genre', 'maxItems', 'max_items', 100, { genre_id: 7 }],
  ['all_genres', 'maxItemsPerGenre', 'max_items_per_genre', 50, {}],
  ['list', 'maxRows', 'max_rows', 20, { list_update_source_prefix: 'rec:because:' }],
])('uses the same bounds to display and save %s', async (type, name, key, max, initial) => {
  edit(type, initial)
  expect(field(name).get('input').attributes('max')).toBe(String(max))
  await change(name, String(max + 1))
  page.vm.save()
  expect(page.emitted('save')).toBeUndefined()
  await change(name, String(max))
  page.vm.save()
  expect(page.emitted('save')[0][0].config[key]).toBe(max)
  expect(initial[key]).toBeUndefined()
})

it('clears fields from previous section types and preserves the playback category key', async () => {
  edit()
  expect(field('maxItems').get('input').attributes('placeholder')).toBe('20')
  await change('sectionType', 'trailers')
  await change('mediaType', 'MOVIES')
  await change('trailerSearchTerm', 'Demo')
  await change('sectionType', 'continue_watching')
  expect(field('maxItems')).toBeUndefined()
  expect(field('trailerSearchTerm')).toBeUndefined()
  await change('contentType', 'episode')
  page.vm.save()
  expect(page.emitted('save')[0][0].config).toEqual({ content_type: 'episode' })
})

it('switches hero sources without carrying a list into a library search', async () => {
  edit('hero_carousel', { source_type: 'list', list_guid: 'prior' }, 'MOVIES')
  expect(field('maxItems').get('input').attributes('placeholder')).toBe('10')
  expect(field('list')).toBeDefined()
  await change('sourceType', 'dynamic_search')
  expect(field('list')).toBeUndefined()
  expect(field('mediaType')).toBeUndefined()
  expect(field('favoriteState')).toBeUndefined()
  await change('searchQuery', 'Demo')
  page.vm.save()
  expect(page.emitted('save')[0][0].config).toEqual({
    source_type: 'dynamic_search',
    filters: { query: 'Demo' },
  })
})

it('keeps negative filters and clears a game platform when switching libraries', async () => {
  edit('dynamic_search')
  await change('platform', 7)
  await change('favoriteState', false)
  await change('mediaType', 'MOVIES')
  expect(field('platform')).toBeUndefined()
  page.vm.save()
  const { filters } = page.emitted('save')[0][0].config
  expect(filters.is_favorite).toBe(false)
  expect(filters.media_type).toBe('MOVIES')
  expect(filters.platform_id).toBeUndefined()
})
