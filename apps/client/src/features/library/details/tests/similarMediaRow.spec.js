import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import SimilarMediaRow from 'src/features/library/details/SimilarMediaRow.vue'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'
import { getSimilarMedia } from 'src/features/library/recommendations'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('src/features/library/recommendations', () => ({
  getSimilarMedia: vi.fn(),
}))
vi.mock('src/features/playback/progress/historyApi', () => ({
  getShowResume: async () => ({ episode: { guid: 'next' } }),
}))

it('uses the library row and ignores a late response from the previous title', async () => {
  let finish
  const show = { guid: 's', media_type: 'SHOWS', title: 'Show', poster_path: '/s.jpg' }
  getSimilarMedia.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
  getSimilarMedia.mockResolvedValueOnce([show, { guid: 'missing' }])
  const view = mount(SimilarMediaRow, {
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
