import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import FavoritesSection from 'src/features/library/sections/FavoritesSection.vue'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('src/shared/api/cachedRequests', () => ({ cachedApiGet: vi.fn() }))

function favorites(section, mediaType = null) {
  return mount(FavoritesSection, {
    props: { section, mediaType },
    global: { stubs: { MediaRowSection: true } },
  })
}

afterEach(() => vi.clearAllMocks())

it.each([
  ['MUSIC', 'BOOKS', 'music', 12, 12],
  [null, 'BOOKS', 'books', 150, 100],
  ['SHOWS', null, 'shows', null, 20],
  [null, null, null, null, 20],
])(
  'filters favorites before pagination for library %s and row %s',
  async (library, type, prefix, limit, expected) => {
    cachedApiGet.mockResolvedValue({ data: { items: [] } })
    const view = favorites({ config: { media_type: type, max_items: limit } }, library)
    await flushPromises()
    expect(cachedApiGet).toHaveBeenCalledExactlyOnceWith(
      '/api/favorites',
      {
        params: {
          available_only: true,
          per_page: expected,
          ...(prefix ? { type_prefix: prefix } : {}),
        },
      },
      expect.any(Object),
    )
    view.unmount()
  },
)

it('keeps a rendered empty row without a second request', async () => {
  const view = favorites({ rendered_items: [] }, 'GAMES')
  await flushPromises()
  expect(cachedApiGet).not.toHaveBeenCalled()
  view.unmount()
})
