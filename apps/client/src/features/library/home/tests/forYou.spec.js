import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import ListSection from 'src/features/library/sections/ListSection.vue'
import { cachedApiGet } from 'src/shared/api/cachedRequests'

vi.mock('vue-router', () => ({ useRouter: () => ({}) }))
vi.mock('src/features/library/home/useMediaSection', () => ({
  useMediaSection: () => ({ getPosterUrl: () => 'poster' }),
}))
vi.mock('src/features/library/lists/useListTranslation', () => ({
  useListTranslation: () => ({ getListName: (list) => list.name }),
}))
vi.mock('src/shared/api/cachedRequests', () => ({ cachedApiGet: vi.fn() }))
vi.mock('src/features/library/sections/MediaRowSection.vue', () => ({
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
it('preserves independent rows for other prefixes', async () => {
  let reveal
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(callback) {
        this.callback = callback
      }
      observe(target) {
        reveal = () => this.callback([{ target, isIntersecting: true }], this)
      }
      disconnect() {}
    },
  )
  const view = render({
    config: { list_update_source_prefix: 'rec:because:' },
    rendered_prefix_lists: lists,
  })
  try {
    await flushPromises()
    expect(view.findAllComponents({ name: 'MediaRowSection' })).toHaveLength(1)
    reveal()
    await flushPromises()
    expect(view.findAllComponents({ name: 'MediaRowSection' })).toHaveLength(2)
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

const album = { guid: 'album', media_type: 'ALBUMS' }
const song = { guid: 'song', type: 'SONG' }
const book = { guid: 'book', type: 'BOOK' }
const audio = { guid: 'audio', media_type: 'AUDIOBOOK' }
const game = { guid: 'game', type: 'GAME' }
const photo = { guid: 'photo', media_type: 'PHOTOS' }
const clip = { guid: 'video', media_type: 'HOME_VIDEOS' }

it.each([
  ['MOVIES', ['movie']],
  ['SHOWS', ['show']],
  ['MUSIC', ['album', 'song']],
  ['BOOKS', ['book', 'audio']],
  ['GAMES', ['game']],
  ['PHOTOS', []],
  ['UNKNOWN', []],
])(
  'limits cached mixed recommendations to %s before applying the item limit',
  async (mediaType, expected) => {
    const view = render(
      {
        config: { ...config, max_items: 2 },
        rendered_prefix_lists: [
          ...lists,
          { guid: 'mixed', items: [movie, show, album, song, book, audio, game, photo, clip] },
        ],
      },
      mediaType,
    )
    await flushPromises()
    const rows = view.findAllComponents({ name: 'MediaRowSection' })
    expect(rows).toHaveLength(1)
    expect(rows[0].props('items').map((item) => item.guid)).toEqual(expected)
    view.unmount()
  },
)

it('asks for only the active library and ignores late responses after switching libraries', async () => {
  let finish
  cachedApiGet.mockReset().mockImplementation(async (url, { params }) => {
    if (url === '/api/lists') {
      return { data: { items: [{ guid: params.update_source.split(':').pop() }] } }
    }
    if (url === '/api/lists/books/items')
      return new Promise((resolve) => {
        finish = resolve
      })
    return { data: { items: [movie, album].map((item_data) => ({ item_data })) } }
  })
  const view = render({ config }, 'BOOKS')
  await flushPromises()
  await view.setProps({ mediaType: 'MUSIC' })
  await flushPromises()
  finish({ data: { items: [{ item_data: book }] } })
  await flushPromises()
  expect(cachedApiGet.mock.calls.map(([url, { params }]) => [url, params])).toEqual([
    ['/api/lists', { owner: 'me', update_source: 'rec:for_you:books', per_page: 1 }],
    ['/api/lists/books/items', { available_only: true, library_type: 'BOOKS', per_page: 4 }],
    ['/api/lists', { owner: 'me', update_source: 'rec:for_you:music', per_page: 1 }],
    ['/api/lists/music/items', { available_only: true, library_type: 'MUSIC', per_page: 4 }],
  ])
  expect(
    view
      .getComponent({ name: 'MediaRowSection' })
      .props('items')
      .map((x) => x.guid),
  ).toEqual(['album'])
  view.unmount()
})

it('drops an in-flight response when the server supplies a rendered row instead', async () => {
  let resolve
  cachedApiGet.mockImplementationOnce(() => new Promise((done) => (resolve = done)))
  const view = render({ config }, 'BOOKS')
  await flushPromises()
  await view.setProps({
    mediaType: 'MUSIC',
    section: { config, rendered_prefix_lists: [{ guid: 'music', items: [movie, song] }] },
  })
  const calls = cachedApiGet.mock.calls.length
  resolve({ data: { items: [{ guid: 'late' }] } })
  await flushPromises()
  expect(cachedApiGet).toHaveBeenCalledTimes(calls)
  expect(view.getComponent({ name: 'MediaRowSection' }).props('items')).toEqual([song])
  view.unmount()
})
