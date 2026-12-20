import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import ListSection from 'src/components/sections/ListSection.vue'
import FavoritesSection from 'src/components/sections/FavoritesSection.vue'

vi.mock('src/stores/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('vue-router', () => ({ useRouter: () => ({}) }))
vi.mock('src/composables/useApiResponseCache', () => ({ cachedApiGet: vi.fn() }))
vi.mock('src/composables/useListTranslation', () => ({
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
