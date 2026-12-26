import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { ref } from 'vue'
import { QIcon } from 'quasar'
import ListSection from 'src/features/library/sections/ListSection.vue'
import FavoritesSection from 'src/features/library/sections/FavoritesSection.vue'
import TrailersSection from 'src/features/library/sections/TrailersSection.vue'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { usePosterBadges } from 'src/features/library/artwork/usePosterBadges'

vi.mock('src/features/library/artwork/usePosterBadges', () => ({
  usePosterBadges: vi.fn(() => ref(null)),
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({}) }))
vi.mock('src/shared/api/cachedRequests', () => ({ cachedApiGet: vi.fn() }))
vi.mock('src/features/library/lists/useListTranslation', () => ({
  useListTranslation: () => ({ getListName: (list) => list.name }),
}))

const movie = { guid: 'movie', title: 'Movie', media_type: 'MOVIES', poster_path: '/movie.jpg' }
const items = [
  { ...movie, content_rating: 'FSK 12', min_age: 12 },
  { ...movie, guid: 'show', media_type: 'SHOWS', min_age: 0 },
  { ...movie, guid: 'unknown' },
]
const slot = { template: '<div><slot /></div>' }
const posterOptions = {
  mocks: { $t: (key) => key },
  stubs: { QCard: slot, QBadge: slot, ArtworkImage: slot, QIcon: true },
}

it('distinguishes known downloads from files without guessing resolutions from row status', async () => {
  const badge = ref({ local: false, downloadable: true, resolution: '1080p', hdr: false })
  usePosterBadges.mockReturnValueOnce(badge)
  const card = { ...movie, availability_status: 'downloadable' }
  const view = mount(FavoritesSection, {
    props: { section: { rendered_items: [card] } },
    global: {
      ...posterOptions,
      components: { QIcon },
      stubs: { QCard: slot, ArtworkImage: slot, QTooltip: true },
    },
  })
  await flushPromises()
  const source = () => view.get('.file-badges')
  expect(source().get('.mdi-cloud-download-outline').attributes('aria-label')).toBe(
    'common.onDemand',
  )
  expect(source().text()).toBe('1080p')
  expect(source().find('.mdi-check-circle').exists()).toBe(false)
  badge.value = { local: false, downloadable: true }
  await flushPromises()
  expect(source().text()).toBe('')
  badge.value = { local: true, resolution: '4K', hdr: true }
  await flushPromises()
  expect(source().get('.mdi-check-circle').attributes('aria-label')).toBe('common.onServer')
  expect(source().text()).toBe('4KHDR')
  badge.value = { local: false }
  await flushPromises()
  expect(view.find('.file-badges').exists()).toBe(false)
  view.unmount()
})

it.each([
  ['complete', 'mdi-download-circle', 'common.onDevice'],
  ['partial', 'mdi-download-circle-outline', 'common.partlyOnDevice'],
])('uses one icon without text for %s device availability', async (device, icon, label) => {
  const badge = ref({ local: true, downloadable: true, device })
  usePosterBadges.mockReturnValueOnce(badge)
  const view = mount(FavoritesSection, {
    props: { section: { rendered_items: [movie] } },
    global: {
      ...posterOptions,
      components: { QIcon },
      stubs: { QCard: slot, ArtworkImage: slot, QTooltip: true },
    },
  })
  await flushPromises()
  const source = () => view.get('.file-badges')
  expect(source().findAll('[role=img]')).toHaveLength(1)
  expect(
    source()
      .get('.' + icon)
      .attributes('aria-label'),
  ).toBe(label)
  expect(source().text()).toBe('')
  expect(source().find('q-tooltip-stub').exists()).toBe(false)
  badge.value = { local: true, format: 'FLAC' }
  await flushPromises()
  expect(source().findAll('[role=img]')).toHaveLength(1)
  expect(source().get('.mdi-check-circle').attributes('aria-label')).toBe('common.onServer')
  expect(source().text()).toBe('FLAC')
  view.unmount()
})

it.each([
  [
    'favorites',
    FavoritesSection,
    {
      rendered_items: items.map((item) => ({
        ...item,
        media_item_guid: item.guid,
        guid: 'favorite-' + item.guid,
      })),
    },
  ],
  [
    'for you',
    ListSection,
    {
      config: { list_update_source_prefix: 'rec:for_you:' },
      rendered_prefix_lists: [{ guid: 'list', items }],
    },
  ],
])('renders the shared poster badges in %s', async (_, component, section) => {
  const view = mount(component, {
    props: { section },
    global: posterOptions,
  })
  await flushPromises()
  const cards = view.findAll('.media-item').filter((card) => !card.find('.see-all-card').exists())
  expect(cards).toHaveLength(items.length)
  for (const card of cards) {
    const poster = card.get('.poster-card')
    await poster.trigger('mouseenter')
    expect(card.get('.poster-caption strong').text()).toBe(movie.title)
    expect(poster.text()).not.toContain(movie.title)
    expect(poster.attributes('aria-label')).toBe(movie.title)
    expect(poster.find('.poster-overlay').exists()).toBe(false)
  }
  const ratings = view.findAll('.age-badge')
  expect(ratings.map((badge) => badge.text())).toEqual(['FSK 12', '0+'])
  // QCard otherwise changes the corners when a file badge or progress bar appears.
  for (const badge of ratings) expect(badge.classes()).toContain('q--avoid-card-border')
  expect(view.get('.poster-image').attributes('src')).toContain(
    '/api/overlays/serve/movie?target=POSTER',
  )
  view.unmount()
})

it('shows the game year and omits the platform even on hover or without a date', async () => {
  const game = {
    ...movie,
    guid: 'game',
    media_type: 'GAMES',
    title: 'Game',
    platforms: [{ name: 'PC' }],
  }
  const view = mount(FavoritesSection, {
    props: {
      section: {
        rendered_items: [
          { ...game, release_date: '2021-01-01' },
          { ...game, guid: 'year', year: 1996 },
          { ...game, guid: 'undated' },
        ],
      },
    },
    global: posterOptions,
  })
  await flushPromises()
  expect(view.findAll('.poster-caption .ellipsis').map((line) => line.text())).toEqual([
    '2021',
    '1996',
    '',
  ])
  const poster = view.get('.poster-card')
  await poster.trigger('mouseenter')
  expect(poster.find('.poster-overlay').exists()).toBe(false)
  expect(view.text()).not.toContain('PC')
  view.unmount()
})

it('keeps the scroll width and reveals offscreen cards before the focus reaches them', async () => {
  const entries = Array.from({ length: 60 }, (_, i) => ({ ...movie, guid: 'movie-' + i }))
  const view = mount(ListSection, {
    props: { section: { rendered_items: entries } },
    global: posterOptions,
  })
  const row = view.get('.media-scrollable-row')
  expect(row.findAll('.media-item')).toHaveLength(60)
  expect(row.findAll('.poster-card').length).toBeLessThan(30)
  Object.defineProperties(row.element, {
    scrollWidth: { value: 12000 },
    clientWidth: { value: 1000 },
  })
  row.element.scrollLeft = 6000
  await row.trigger('scroll')
  expect(row.find('[data-couch-item="movie-36"]').exists()).toBe(true)
  expect(row.find('[data-couch-item="movie-59"]').exists()).toBe(false)
  row.element.scrollLeft = 11000
  await row.trigger('scroll')
  await row.get('[data-couch-item="movie-59"]').trigger('click')
  expect(view.emitted('navigate-to-item')[0][0].guid).toBe('movie-59')
  row.element.scrollLeft = 0
  await row.trigger('scroll')
  expect(row.findAll('.poster-card')).toHaveLength(60)
  view.unmount()
})

it('keeps trailer titles, years and counts visible below the artwork without hovering', async () => {
  const entry = { media_item: { ...movie, release_date: '2021-01-03' }, trailer_count: 2 }
  const view = mount(TrailersSection, {
    props: { section: { rendered_items: [entry] } },
    global: posterOptions,
  })
  await flushPromises()
  expect(view.get('.poster-caption strong').text()).toBe(movie.title)
  expect(view.get('.poster-caption .ellipsis').text()).toBe('2021 · trailersPage.trailerCount')
  expect(view.get('.poster-card').text()).not.toContain(movie.title)
  view.unmount()
})

it('keeps ratings and friends visible on focus without repeating the title or year', async () => {
  const rated = {
    ...movie,
    rating: 88,
    release_date: '2023-06-05',
    friend_watchers: [{ display_name: 'Viewer' }],
  }
  const view = mount(FavoritesSection, {
    props: { section: { rendered_items: [rated] } },
    global: posterOptions,
  })
  await flushPromises()
  const poster = view.get('.poster-card')
  await poster.trigger('focus')
  expect(poster.get('.poster-overlay').text()).toContain('88/100')
  expect(poster.get('.friend-watchers').text()).toContain('recs.friends_watched_by')
  expect(poster.text()).not.toContain(movie.title)
  expect(poster.text()).not.toContain('2023')
  expect(view.get('.poster-caption .ellipsis').text()).toBe('2023')
  view.unmount()
})

it('hides the row when a cached library layout has only recommendations for other types', async () => {
  const view = mount(ListSection, {
    props: {
      mediaType: 'BOOKS',
      section: {
        config: { list_update_source_prefix: 'rec:for_you:' },
        rendered_prefix_lists: [{ guid: 'list', items }],
      },
    },
    global: { mocks: { $t: (key) => key } },
  })
  await flushPromises()
  expect(view.find('.section-container').exists()).toBe(false)
  view.unmount()
})

it('filters rendered favorites by library, including the music subtypes', async () => {
  const album = { ...movie, guid: 'album', media_type: 'ALBUMS' }
  const view = mount(FavoritesSection, {
    props: { mediaType: 'MUSIC', section: { rendered_items: [...items, album] } },
    global: { stubs: { MediaRowSection: true } },
  })
  await flushPromises()
  expect(view.getComponent({ name: 'MediaRowSection' }).props('items')).toEqual([album])
  view.unmount()
})

it('does not replace rendered music favorites with a late books response', async () => {
  let resolve
  cachedApiGet.mockImplementationOnce(() => new Promise((done) => (resolve = done)))
  const view = mount(FavoritesSection, {
    props: { mediaType: 'BOOKS', section: {} },
    global: { stubs: { MediaRowSection: true } },
  })
  const track = { ...movie, guid: 'track', media_type: 'SONGS' }
  await view.setProps({
    mediaType: 'MUSIC',
    section: { rendered_items: [...items, track] },
  })
  resolve({ data: { items: [{ ...movie, media_type: 'BOOKS' }] } })
  await flushPromises()
  expect(view.getComponent({ name: 'MediaRowSection' }).props('items')).toEqual([track])
  view.unmount()
})
