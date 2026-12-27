import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi, beforeEach } from 'vitest'
import { reactive } from 'vue'
import { useSearchFilters } from 'src/features/search/useSearchFilters'
import { buildSearchPayload } from 'src/features/search/searchPayload'
import { getGenres, getGenresWithItems, searchMedia } from 'src/features/search/searchApi'
import AllGenresSection from 'src/features/library/sections/AllGenresSection.vue'
import GenreSection from 'src/features/library/sections/GenreSection.vue'
import LatestItemsSection from 'src/features/library/sections/LatestItemsSection.vue'
import FavoritesSection from 'src/features/library/sections/FavoritesSection.vue'
import ListSection from 'src/features/library/sections/ListSection.vue'
import TrailersSection from 'src/features/library/sections/TrailersSection.vue'
import DynamicSearchSection from 'src/features/library/sections/DynamicSearchSection.vue'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'

const { push, returnTarget } = vi.hoisted(() => ({ push: vi.fn(), returnTarget: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('src/shared/navigation/useCouchMode', () => ({ controllerReturnTarget: returnTarget }))
vi.mock('src/features/search/searchApi', () => ({
  getGenresWithItems: vi.fn(),
  getGenres: vi.fn(),
  searchMedia: vi.fn(),
}))

vi.mock('src/features/library/lists/useListTranslation', () => ({
  useListTranslation: () => ({ getListName: (list) => list.name }),
}))

const movie = { guid: 'movie', title: 'Movie', media_type: 'MOVIES' }
const album = { guid: 'album', title: 'Album', media_type: 'ALBUMS' }
const slot = { template: '<div><slot /></div>' }
const global = {
  mocks: { $t: (key) => (key === 'common.seeAll' ? 'Alle anzeigen' : key) },
  stubs: {
    DeferredSection: {
      ...slot,
      mounted() {
        this.$emit('reveal')
      },
    },
    QCard: slot,
    QBadge: slot,
    QIcon: true,
    QSkeleton: true,
    QSpinnerDots: true,
    ArtworkImage: slot,
  },
}
beforeEach(() => {
  push.mockClear()
  returnTarget.mockReset()
  searchMedia.mockReset()
})

// Follow the same URL -> filters -> request path as SearchResultsPage.
function searchRequest() {
  expect(push).toHaveBeenCalledOnce()
  const url = new URL(push.mock.calls[0][0], 'https://example.test')
  expect(url.pathname).toBe('/search')
  const route = reactive({ query: Object.fromEntries(url.searchParams) })
  let request
  const stop = useSearchFilters(route, {}).onQueryChange((query, filters) => {
    request = buildSearchPayload({ ...filters, query })
  })
  stop()
  return request
}

it.each([
  [
    DynamicSearchSection,
    null,
    { filters: { sort_order: 'desc' } },
    { sort_by: 'created_at', sort_order: 'desc' },
  ],
  [
    GenreSection,
    null,
    { genre_id: 7, filters: { has_poster: false, availability: 'local' } },
    { genre_id: 7, has_poster: false, availability: 'local' },
  ],
  [
    LatestItemsSection,
    'MOVIES',
    {},
    { media_type: 'MOVIES', sort_by: 'created_at', sort_order: 'desc' },
  ],
  [FavoritesSection, 'MUSIC', {}, { media_type: 'MUSIC', is_favorite: true }],
  [
    DynamicSearchSection,
    'MOVIES',
    { filters: { query: 'A & B', year_from: 2001, is_played: false, genres: ['Drama', 'Crime'] } },
    {
      media_type: 'MOVIES',
      query: 'A & B',
      year_from: 2001,
      is_played: false,
      genres: ['Drama', 'Crime'],
    },
  ],
])(
  'adds a final search card for %o with the same scope as its row',
  async (component, mediaType, config, expected) => {
    const item = mediaType === 'MUSIC' ? album : movie
    const section = { title: 'My row', config, rendered_items: [item] }
    const view = mount(component, { props: { section, mediaType }, global })
    await flushPromises()
    expect(view.find('.section-header button, .see-all-btn').exists()).toBe(false)
    const cells = view.findAll('.media-item')
    expect(cells).toHaveLength(2)
    await cells[0].get('.poster-card').trigger('click')
    expect(view.emitted('navigate-to-item')[0][0].guid).toBe(item.guid)
    expect(push).not.toHaveBeenCalled()
    const card = cells.at(-1).get('.poster-card.see-all-card')
    expect(card.classes().includes('poster-card--square')).toBe(item === album)
    for (const cell of cells) expect(cell.classes('media-item--square')).toBe(item === album)
    expect(card.attributes('aria-label')).toBe('Alle anzeigen · My row')
    expect(card.attributes('data-tv-play')).toBeUndefined()
    expect(card.attributes('aria-keyshortcuts')).toBeUndefined()
    await card.trigger('keydown', { key: 'Enter' })
    expect(view.emitted('play-item')).toBeUndefined()
    expect(searchRequest()).toEqual({
      search_type: 'all',
      per_page: 50,
      page: 1,
      availability: 'ready',
      ...expected,
    })
    expect(searchMedia).not.toHaveBeenCalled()
    view.unmount()
  },
)

const listId = 'c4b03ca4-7336-4189-bcb6-69caea64df62'
it.each([
  [
    ListSection,
    {
      rendered_items: [movie],
      rendered_list_guid: listId,
      config: { filters: { has_poster: false } },
    },
    'MOVIES',
    { list_guid: listId, has_poster: false, media_type: 'MOVIES' },
  ],
  [
    ListSection,
    { rendered_items: [movie], config: { list_guid: listId } },
    null,
    { list_guid: listId },
  ],
  [
    ListSection,
    {
      config: { list_update_source_prefix: 'rec:for_you:' },
      rendered_prefix_lists: [
        { guid: 'one', items: [movie] },
        { guid: 'two', items: [album] },
      ],
    },
    null,
    { for_you: true },
  ],
  [
    ListSection,
    {
      config: { list_update_source_prefix: 'rec:for_you:' },
      rendered_prefix_lists: [{ guid: 'one', items: [album] }],
    },
    'MUSIC',
    { for_you: true, media_type: 'MUSIC' },
  ],
  [
    ListSection,
    {
      config: { list_update_source_prefix: 'rec:because:' },
      rendered_prefix_lists: [{ guid: listId, name: 'Because', items: [movie] }],
    },
    null,
    { list_guid: listId },
  ],
  [
    TrailersSection,
    {
      config: { media_type: 'MOVIES', search_term: '  A & B  ' },
      rendered_items: [{ media_item: movie, trailer_count: 2 }],
    },
    null,
    {
      has_trailer: true,
      media_type: 'MOVIES',
      query: 'A & B',
      sort_by: 'created_at',
      sort_order: 'desc',
    },
  ],
])('opens the scoped search for %o', async (component, section, mediaType, expected) => {
  const view = mount(component, { props: { section, mediaType }, global })
  await flushPromises()
  await view.get('.see-all-card').trigger('click')
  expect(searchRequest()).toEqual({
    search_type: 'all',
    per_page: 50,
    page: 1,
    availability: 'ready',
    ...expected,
  })
  view.unmount()
})

it('does not open a catalog-wide search when the list is unavailable', () => {
  const section = { title: 'List', rendered_items: [movie] }
  const view = mount(ListSection, { props: { section }, global })
  expect(view.find('.see-all-card').exists()).toBe(false)
  view.unmount()
})

it('keeps only substantial automatic genre rows on Home and does not count the action card', async () => {
  const items = Array.from({ length: 5 }, (_, i) => ({ ...movie, guid: String(i) }))
  getGenresWithItems.mockResolvedValueOnce([
    { id: 1, name: 'Rare', items: items.slice(0, 1) },
    { id: 4, name: 'Short', items: items.slice(0, 4) },
    { id: 5, name: 'Drama', items },
  ])
  const view = mount(AllGenresSection, { props: { section: { guid: 'genres' } }, global })
  await flushPromises()
  expect(view.findAll('.section-title').map((el) => el.text())).toEqual(['Drama'])
  expect(view.findAll('.media-item')).toHaveLength(6)
  await view.get('.see-all-card').trigger('click')
  expect(searchRequest()).toEqual({
    genre_id: 5,
    search_type: 'all',
    per_page: 50,
    page: 1,
    availability: 'ready',
  })
  view.unmount()
})

it('skips requests for tiny genres and checks the size again after applying filters', async () => {
  const items = Array.from({ length: 5 }, (_, i) => ({ ...movie, guid: String(i) }))
  getGenresWithItems.mockResolvedValueOnce([
    { id: 1, name: 'Rare', items: [movie] },
    { id: 2, name: 'Few matches', items },
    { id: 3, name: 'Enough matches', items },
  ])
  searchMedia
    .mockResolvedValueOnce({ hits: items.slice(0, 4) })
    .mockResolvedValueOnce({ hits: items })
  const filters = { has_poster: false, platform_id: 7 }
  const view = mount(AllGenresSection, {
    props: { section: { guid: 'genres', config: { filters, max_items_per_genre: 16 } } },
    global,
  })
  await flushPromises()
  expect(getGenres).not.toHaveBeenCalled()
  expect(getGenresWithItems).toHaveBeenLastCalledWith({
    available_only: true,
    max_items_per_genre: 5,
  })
  expect(searchMedia.mock.calls.map(([payload]) => payload.genre_id)).toEqual([2, 3])
  expect(view.findAll('.section-title').map((el) => el.text())).toEqual(['Enough matches'])
  expect(view.findAll('.artwork-fallback')).toHaveLength(5)
  await view.get('.see-all-card').trigger('click')
  expect(searchRequest()).toEqual({ ...searchMedia.mock.calls[1][0], per_page: 50 })
  view.unmount()
})

it('links each populated genre to its own search within the current library', async () => {
  getGenresWithItems.mockResolvedValueOnce([
    { id: 4, name: 'Drama', items: [movie] },
    { id: 5, name: 'Empty', items: [] },
    { id: 6, name: 'Comedy', items: [movie] },
  ])
  const view = mount(AllGenresSection, {
    props: { section: { guid: 'genres' }, mediaType: 'MOVIES' },
    global,
  })
  await flushPromises()
  const cards = view.findAll('.media-item:last-child .see-all-card')
  expect(cards).toHaveLength(2)
  for (const [i, id] of [4, 6].entries()) {
    push.mockClear()
    await cards[i].trigger('click')
    expect(searchRequest()).toMatchObject({ genre_id: id, media_type: 'MOVIES' })
  }
  view.unmount()
})

it('only exposes the link once its row is ready and the last poster is rendered', async () => {
  const items = Array.from({ length: 60 }, (_, i) => ({ ...movie, guid: String(i) }))
  const props = { title: 'Action', items, seeAllFilters: { genre_id: 4 } }
  const view = mount(MediaRowSection, { props: { ...props, loading: true }, global })
  expect(view.find('.see-all-card').exists()).toBe(false)
  await view.setProps({ loading: false })
  const row = view.get('.media-scrollable-row')
  expect(row.findAll('.media-item')).toHaveLength(61)
  expect(row.find('.see-all-card').exists()).toBe(false)
  Object.defineProperty(row.element, 'scrollWidth', { value: 12000 })
  row.element.scrollLeft = 11000
  await row.trigger('scroll')
  const item = row.get('.see-all-card').attributes('data-couch-item')
  expect(row.findAll('.poster-card')).toHaveLength(61)
  view.unmount()

  returnTarget.mockReturnValue({ item })
  const restored = mount(MediaRowSection, { props, global })
  expect(restored.find('.see-all-card').exists()).toBe(true)
  await restored.setProps({ items: [], emptyText: 'Empty' })
  expect(restored.find('.see-all-card').exists()).toBe(false)
  await restored.setProps({ items: [movie], seeAllFilters: null })
  expect(restored.find('.see-all-card').exists()).toBe(false)
  restored.unmount()
})

it('uses exactly the allocated posters and never fetches a second set of genres', async () => {
  getGenresWithItems.mockClear()
  getGenres.mockClear()
  searchMedia.mockClear()
  const genre = { id: 8, name: 'Drama', items: [movie] }
  const section = { guid: 'genres', rendered_genres: [genre] }
  const view = mount(AllGenresSection, {
    props: { section, mediaType: 'MOVIES' },
    global,
  })
  await flushPromises()
  expect(view.get('.section-title').text()).toBe('Drama')
  expect(view.findAll('.media-item')).toHaveLength(2)
  await view.get('.see-all-card').trigger('click')
  expect(searchRequest()).toMatchObject({
    genre_id: 8,
    media_type: 'MOVIES',
    availability: 'ready',
  })
  await view.setProps({ section: { ...section, rendered_genres: [] } })
  expect(view.find('.media-item').exists()).toBe(false)
  view.unmount()
  const empty = mount(AllGenresSection, {
    props: { section: { ...section, rendered_genres: [] } },
    global,
  })
  await flushPromises()
  expect(empty.find('.media-item').exists()).toBe(false)
  expect(getGenresWithItems).not.toHaveBeenCalled()
  expect(getGenres).not.toHaveBeenCalled()
  expect(searchMedia).not.toHaveBeenCalled()
  empty.unmount()
})

it('reserves the full height of covers and the matching final card before mounting them', () => {
  const items = Array.from({ length: 60 }, (_, i) => ({
    ...[movie, album][i % 2],
    guid: String(i),
  }))
  const view = mount(MediaRowSection, {
    props: { title: 'Mixed', items, seeAllFilters: { genre_id: 4 } },
    global,
  })
  const slots = view.findAll('.media-item')
  expect(slots[59].find('.poster-card').exists()).toBe(false)
  expect(slots[58].classes('media-item--square')).toBe(false)
  expect(slots[59].classes('media-item--square')).toBe(true)
  expect(slots.at(-1).classes('media-item--square')).toBe(true)
  view.unmount()
})
