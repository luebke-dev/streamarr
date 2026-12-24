import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import ListSection from 'src/features/library/sections/ListSection.vue'
import FavoritesSection from 'src/features/library/sections/FavoritesSection.vue'
import { cachedApiGet } from 'src/shared/api/cachedRequests'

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
    global: {
      mocks: { $t: (key) => key },
      stubs: { QCard: slot, QBadge: slot, ArtworkImage: slot, QIcon: true },
    },
  })
  await flushPromises()
  expect(view.findAll('.age-badge').map((badge) => badge.text())).toEqual(['FSK 12', '0+'])
  expect(view.get('.poster-image').attributes('src')).toContain(
    '/api/overlays/serve/movie?target=POSTER',
  )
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
