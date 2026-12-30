import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import RelatedMediaRows from 'src/features/library/details/RelatedMediaRows.vue'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'
import { getMovieCollection, getSimilarMedia } from 'src/features/library/recommendations'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('src/features/library/recommendations', () => ({
  getSimilarMedia: vi.fn(),
  getMovieCollection: vi.fn(),
}))
vi.mock('src/features/library/mediaService', () => ({
  getMediaAvailability: async () => ({ status: 'available', target_guid: 'next' }),
}))

it('uses the library row and ignores a late response from the previous title', async () => {
  let finish
  const show = { guid: 's', media_type: 'SHOWS', title: 'Show', poster_path: '/s.jpg' }
  getSimilarMedia.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
  getSimilarMedia.mockResolvedValueOnce([show, { guid: 'missing' }])
  const view = mount(RelatedMediaRows, {
    props: { itemGuid: 'old', itemTitle: 'First' },
    global: {
      mocks: { $t: (key, { title }) => title },
      stubs: { MediaRowSection: true },
    },
  })
  expect(view.getComponent(MediaRowSection).props('loading')).toBe(true)
  await view.setProps({ itemGuid: 'current', itemTitle: 'Second' })
  await flushPromises()
  expect(getSimilarMedia.mock.calls[0][2].aborted).toBe(true)
  finish([])
  await flushPromises()
  const row = view.getComponent(MediaRowSection)
  expect(row.props()).toMatchObject({ title: 'Second', loading: false, items: [show] })
  row.vm.$emit('item-click', show)
  expect(push).toHaveBeenLastCalledWith('/media/s')
  row.vm.$emit('play-item', show)
  await flushPromises()
  expect(push).toHaveBeenLastCalledWith('/play/next?type=episode')
  view.unmount()
})

it('shows the complete series without duplicates and sends selected films to their detail pages', async () => {
  const first = { guid: 'one', media_type: 'MOVIES', title: 'First' }
  const current = { guid: 'two', media_type: 'MOVIES', title: 'Second' }
  const next = { tmdb_id: 3, media_type: 'MOVIES', title: 'Third', availability_status: 'unknown' }
  const other = { guid: 'other', media_type: 'MOVIES', title: 'Other' }
  const parts = [first, current, next]
  getMovieCollection.mockResolvedValueOnce({ name: 'Filmreihe', parts })
  getSimilarMedia.mockClear().mockResolvedValueOnce([first, other]).mockResolvedValueOnce([other])
  const view = mount(RelatedMediaRows, {
    props: { itemGuid: 'two', itemTitle: 'Second', loadCollection: true },
    global: {
      mocks: { $t: (_, { title }) => 'Ähnlich zu ' + title },
      stubs: { MediaRowSection: true },
    },
  })
  await flushPromises()
  expect(getMovieCollection).toHaveBeenCalledExactlyOnceWith('two', expect.any(AbortSignal))
  const rows = view.findAllComponents(MediaRowSection)
  expect(rows).toHaveLength(2)
  expect(rows[0].props()).toMatchObject({ title: 'Filmreihe', items: parts, currentGuid: 'two' })
  expect(rows[1].props()).toMatchObject({ title: 'Ähnlich zu Second', items: [other] })
  rows[0].vm.$emit('item-click', current)
  expect(view.emitted('open-part')).toBeUndefined()
  rows[0].vm.$emit('item-click', first)
  rows[0].vm.$emit('item-click', next)
  expect(view.emitted('open-part')).toEqual([[first], [next]])
  await view.setProps({ itemGuid: 'solo', loadCollection: false })
  await flushPromises()
  expect(view.findAllComponents(MediaRowSection)).toHaveLength(1)
  expect(view.getComponent(MediaRowSection).props('items')).toEqual([other])
  expect(getMovieCollection).toHaveBeenCalledTimes(1)
  view.unmount()
})

it('loads a series independently of similar titles and drops late results', async () => {
  let finish
  getMovieCollection
    .mockClear()
    .mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
    .mockResolvedValueOnce({ parts: [{ tmdb_id: 7, title: 'New' }] })
  getSimilarMedia.mockImplementation(() => new Promise(() => {}))
  const view = mount(RelatedMediaRows, {
    props: { itemGuid: 'old', loadCollection: true },
    global: {
      mocks: { $t: (key) => key },
      stubs: { MediaRowSection: true },
    },
  })
  await view.setProps({ itemGuid: 'new' })
  await flushPromises()
  expect(getMovieCollection.mock.calls[0][1].aborted).toBe(true)
  finish({ name: 'Wrong series', parts: [{ guid: 'wrong', title: 'Old' }] })
  await flushPromises()
  const rows = view.findAllComponents(MediaRowSection)
  expect(rows[0].props()).toMatchObject({
    title: 'recs.movie_collection',
    items: [{ tmdb_id: 7, title: 'New' }],
  })
  expect(rows[1].props('loading')).toBe(true)
  view.unmount()
})
