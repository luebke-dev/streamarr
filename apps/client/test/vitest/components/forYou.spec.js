import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import ListSection from 'src/components/sections/ListSection.vue'
import { cachedApiGet } from 'src/composables/useApiResponseCache'

vi.mock('vue-router', () => ({ useRouter: () => ({}) }))
vi.mock('src/composables/useMediaSection', () => ({
  useMediaSection: () => ({ getPosterUrl: () => 'poster' }),
}))
vi.mock('src/composables/useListTranslation', () => ({
  useListTranslation: () => ({ getListName: (list) => list.name }),
}))
vi.mock('src/composables/useApiResponseCache', () => ({ cachedApiGet: vi.fn() }))
vi.mock('src/components/sections/MediaRowSection.vue', () => ({
  default: { name: 'MediaRowSection', props: ['title', 'items'], template: '<div />' },
}))
const movie = { guid: 'movie', type: 'MOVIES' }
const show = { guid: 'show', type: 'SHOWS' }
const lists = [
  { guid: 'a', name: 'Für dich', items: [movie, { guid: 'b' }, { guid: 'c' }, { guid: 'd' }] },
  { guid: 'z', name: 'Für dich', items: [show, movie] },
]
const config = { list_update_source_prefix: 'rec:for_you:', max_items: 4 }
function render(section, mediaType = null) {
  return mount(ListSection, {
    props: { section, mediaType },
    global: { mocks: { $t: (key) => key } },
  })
}
it('mixes ranked home lists once, skips repeats and fills remaining slots', async () => {
  const view = render({ config, rendered_prefix_lists: lists })
  await flushPromises()
  const rows = view.findAllComponents({ name: 'MediaRowSection' })
  expect(rows).toHaveLength(1)
  expect(rows[0].props('title')).toBe('recs.for_you')
  expect(rows[0].props('items').map((item) => item.guid)).toEqual(['movie', 'show', 'b', 'c'])
  rows[0].vm.$emit('item-click', show)
  expect(view.emitted('navigate-to-item')).toEqual([[show]])
  view.unmount()
})
it('mixes lists fetched by the client when no rendered layout is available', async () => {
  cachedApiGet.mockImplementation(async (url) => {
    if (url === '/api/lists') return { data: { items: lists } }
    const list = lists.find((l) => url.split('/')[3] === l.guid)
    return { data: { items: list.items.map((item_data) => ({ item_data })) } }
  })
  const view = render({ config })
  await flushPromises()
  expect(
    view
      .getComponent({ name: 'MediaRowSection' })
      .props('items')
      .map((item) => item.guid),
  ).toEqual(['movie', 'show', 'b', 'c'])
  view.unmount()
})
it('preserves independent rows for other prefixes and library pages', async () => {
  for (const view of [
    render({ config, rendered_prefix_lists: lists }, 'MOVIES'),
    render({ config: { list_update_source_prefix: 'rec:because:' }, rendered_prefix_lists: lists }),
  ]) {
    await flushPromises()
    expect(view.findAllComponents({ name: 'MediaRowSection' })).toHaveLength(2)
    view.unmount()
  }
})
