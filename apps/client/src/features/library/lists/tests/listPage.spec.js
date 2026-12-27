import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { QBtn, QIcon, QItem, QItemLabel, QItemSection, QVirtualScroll } from 'quasar'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from 'src/shared/api/client'
import ListPage from 'src/features/library/lists/ListPage.vue'
import { useListsStore } from 'src/features/library/lists/lists'

const { route, push } = vi.hoisted(() => ({ route: { params: { guid: 'mix' } }, push: vi.fn() }))
vi.mock('vue-router', () => ({ useRoute: () => route, useRouter: () => ({ push }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ locale: { value: 'en-US' }, t: (key) => key }) }))
vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn(), delete: vi.fn() } }))
vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => ({ initialized: true, isAuthenticated: true, user: { guid: 'owner' } }),
}))
vi.mock('src/features/music/audioPlayer', () => ({ useAudioPlayerStore: () => ({}) }))
vi.mock('src/shared/navigation/useCouchMode', () => ({ useCouchMode: () => ({}) }))
vi.mock('src/shared/utils/posterUrls', () => ({ posterUrl: () => null }))
vi.mock('src/features/search/SearchGrid.vue', () => ({ default: { template: '<div />' } }))

const entry = (number) => ({
  guid: 'row-' + number,
  item_type: 'MOVIE',
  item_data: { guid: 'movie-' + number, title: 'Movie ' + number, release_date: '2021-01-01' },
})
const page = (items, total) => ({ data: { items, total, total_pages: Math.ceil(total / 50) } })
const next = () => wrapper.getComponent({ name: 'PageEndTrigger' }).vm.$emit('load')
const switchTo = (view) => wrapper.get(`[aria-label="listPage.${view}View"]`).trigger('click')
let wrapper, store

async function openList(kind, firstPage, total) {
  route.path = '/' + kind + '/mix'
  api.get
    .mockResolvedValueOnce({
      data: { guid: 'mix', name: 'Mix', owner_guid: 'owner', item_count: total },
    })
    .mockResolvedValueOnce(page(firstPage, total))
  wrapper = mount(ListPage, {
    global: {
      components: { QBtn, QIcon, QItem, QItemLabel, QItemSection, QVirtualScroll },
      stubs: { PageEndTrigger: true, QTooltip: true, QMenu: true, ArtworkImage: true },
    },
  })
  await flushPromises()
  await switchTo('list')
  await flushPromises()
}

beforeEach(() => {
  vi.resetAllMocks()
  setActivePinia(createPinia())
  store = useListsStore()
})

afterEach(() => wrapper?.unmount())

it.each(['lists', 'playlists'])(
  'offers management but no item picker on owned %s',
  async (kind) => {
    await openList(kind, [], 0)
    const actions = wrapper.get('.list-actions').findAll('button')
    expect(actions).toHaveLength(1)
    expect(actions[0].attributes('aria-haspopup')).toBe('menu')
    expect(wrapper.get('.list-notice').text()).toContain('listPage.noItemsDesc')
  },
)

describe('list scrolling', () => {
  it.each(['playlists', 'lists'])('shares one loader across both views for %s', async (kind) => {
    await openList(
      kind,
      Array.from({ length: 50 }, (_, i) => entry(i + 1)),
      51,
    )
    expect(wrapper.find('.q-list.list-rows').exists()).toBe(true)
    expect(wrapper.find('table, .q-pagination').exists()).toBe(false)
    expect(wrapper.get('.list-title').text()).toBe('Movie 1')
    await wrapper.get('.list-title').trigger('click')
    expect(push).toHaveBeenCalledWith('/media/movie-1')

    const pending = Promise.withResolvers()
    api.get.mockReturnValueOnce(pending.promise)
    next()
    next()
    await switchTo('grid')
    expect(api.get).toHaveBeenCalledTimes(3)
    expect(api.get).toHaveBeenLastCalledWith(`/api/${kind}/mix/items`, {
      params: { page: 2, per_page: 50 },
    })
    pending.resolve(page([entry(51)], 51))
    await flushPromises()
    await switchTo('list')
    expect(wrapper.getComponent(QVirtualScroll).props('items')).toHaveLength(51)
    expect(wrapper.findComponent({ name: 'PageEndTrigger' }).exists()).toBe(false)
    expect(api.get).toHaveBeenCalledTimes(3)
  })

  it('refills a shifted page after removal and ignores an older failed request', async () => {
    const rows = Array.from({ length: 52 }, (_, i) => entry(i + 1))
    await openList('playlists', rows.slice(0, 50), rows.length)
    const pending = Promise.withResolvers()
    api.get.mockReturnValueOnce(pending.promise).mockResolvedValueOnce(page(rows.slice(1, 51), 51))
    api.delete.mockResolvedValueOnce({})
    next()
    await wrapper.get('.list-row .q-btn').trigger('click')
    await flushPromises()
    pending.reject(new Error('old request failed'))
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(store.currentListItems).toEqual(rows.slice(1, 51))
    expect(push).not.toHaveBeenCalled()

    api.get
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(page(rows.slice(51), 51))
    next()
    await flushPromises()
    expect(store.currentListItems).toHaveLength(50)
    await wrapper.get('[role="alert"] .q-btn').trigger('click')
    await flushPromises()
    expect(store.currentListItems).toEqual(rows.slice(1))
    expect(wrapper.get('.section-title span').text()).toBe('51')
    expect(api.get.mock.calls.slice(1).map(([, config]) => config.params.page)).toEqual([
      1, 2, 1, 2, 2,
    ])
  })
})
