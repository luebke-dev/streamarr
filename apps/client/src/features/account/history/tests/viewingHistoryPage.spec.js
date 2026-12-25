import { flushPromises, mount } from '@vue/test-utils'
import { Intersection } from 'quasar'
import { nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import ViewingHistoryPage from 'src/features/account/history/ViewingHistoryPage.vue'
import {
  getViewingHistory,
  deleteViewingHistoryItem,
} from 'src/features/playback/progress/historyApi'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('src/features/playback/progress/historyApi', () => ({
  getViewingHistory: vi.fn(),
  deleteViewingHistoryItem: vi.fn(),
}))
vi.mock('vue-i18n', () => ({
  useI18n: () => ({
    locale: { value: 'en-US' },
    t: (key, values) => (values?.duration ? key + ' ' + values.duration : key),
  }),
}))
vi.mock('src/features/library/artwork/ArtworkImage.vue', () => ({
  default: { props: ['src'], template: '<img :src="src">' },
}))
const sample = (num = 0) => ({
  guid: 'history-' + num,
  episode_guid: 'ep-' + num,
  content_type: 'episode',
  show_title: 'Series',
  season_number: 1,
  episode_number: num + 1,
  media_item: { guid: 'ep-' + num, title: 'The return', media_type: 'EPISODES' },
  progress_seconds: 900,
  duration_seconds: 1800,
  progress_percentage: 50,
  is_completed: false,
  last_watched_at: new Date().toISOString(),
})

const firstPage = () => Array.from({ length: 20 }, (_, i) => sample(i))
let wrapper, intersect
function mountPage() {
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(callback) {
        this.callback = callback
      }
      observe(target) {
        intersect = (isIntersecting = true) => this.callback([{ target, isIntersecting }], this)
      }
      unobserve() {
        intersect = null
      }
      disconnect() {
        this.unobserve()
      }
    },
  )
  wrapper = mount(ViewingHistoryPage, {
    global: { directives: { Intersection }, stubs: { QPage: { template: '<div><slot /></div>' } } },
  })
}
afterEach(() => {
  wrapper?.unmount()
  intersect = null
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})
it('groups by calendar day and reuses episode navigation and display titles', async () => {
  const older = new Date()
  older.setDate(older.getDate() - 1)
  getViewingHistory.mockResolvedValueOnce({
    items: [
      sample(),
      sample(1),
      { ...sample(2), is_completed: true, last_watched_at: older.toISOString() },
    ],
    total: 3,
  })
  mountPage()
  await flushPromises()
  expect(wrapper.findAll('.day h2').map((node) => node.text())).toEqual([
    'viewingHistory.today',
    'viewingHistory.yesterday',
  ])
  expect(wrapper.find('.title').text()).toBe('Series')
  expect(wrapper.find('.secondary').text()).toContain('S01E01')
  expect(wrapper.findAll('.completed')).toHaveLength(1)
  expect(wrapper.find('.meta').text()).toContain('15:00 / 30:00')
  await wrapper.find('.watch').trigger('click')
  expect(push).toHaveBeenLastCalledWith({ path: '/play/ep-0', query: { type: 'episode' } })
})
it('shows the last game duration without a percentage or an invented time', async () => {
  getViewingHistory.mockResolvedValueOnce({
    items: [3723, 43, 0, null].map((progress_seconds, index) => ({
      ...sample(index),
      media_item: { guid: 'game-' + index, title: 'Game', media_type: 'GAMES' },
      content_type: index ? 'game' : 'games',
      duration_seconds: null,
      progress_seconds,
    })),
    total: 4,
  })
  mountPage()
  await flushPromises()
  expect(wrapper.findAll('.game-time').map((el) => el.text())).toEqual([
    'viewingHistory.gameTime 1:02:03',
    'viewingHistory.gameTime 0:43',
  ])
  expect(wrapper.get('.watch').attributes('aria-label')).toContain('1:02:03')
  expect(wrapper.find('.progress').exists()).toBe(false)
})
it('discards late results after changing filters and distinguishes errors from empty lists', async () => {
  let end
  getViewingHistory.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        end = resolve
      }),
  )
  mountPage()
  getViewingHistory.mockRejectedValueOnce(new Error('offline'))
  wrapper.vm.kind = 'book'
  wrapper.vm.status = 'in_progress'
  await flushPromises()
  expect(getViewingHistory.mock.calls[0][1].aborted).toBe(true)
  expect(getViewingHistory.mock.calls[1][0]).toMatchObject({
    page: 1,
    content_type: 'book',
    status: 'in_progress',
  })
  end({ items: [sample()], total: 1 })
  await flushPromises()
  expect(wrapper.find('.watch').exists()).toBe(false)
  expect(wrapper.text()).toContain('viewingHistory.loadError')
  getViewingHistory.mockResolvedValueOnce({ items: [], total: 0 })
  await wrapper.vm.load()
  await nextTick()
  expect(wrapper.text()).toContain('viewingHistory.noMatches')
})
it('prefetches once at the end and advances past overlapping pages without a button', async () => {
  getViewingHistory.mockResolvedValueOnce({ items: firstPage(), total: 41 })
  mountPage()
  await flushPromises()
  expect(wrapper.text()).not.toContain('viewingHistory.loadMore')
  intersect(false)
  expect(getViewingHistory).toHaveBeenCalledTimes(1)
  let finish
  getViewingHistory.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
  intersect()
  await nextTick()
  expect(intersect).toBeNull()
  expect(wrapper.find('[role="status"]').exists()).toBe(true)
  expect(wrapper.findAll('.watch')).toHaveLength(20)
  finish({ items: Array.from({ length: 20 }, (_, i) => sample(i + 19)), total: 41 })
  await flushPromises()
  expect(wrapper.findAll('.watch')).toHaveLength(39)
  getViewingHistory.mockResolvedValueOnce({ items: [sample(39)], total: 41 })
  intersect()
  await flushPromises()
  expect(getViewingHistory.mock.calls.map(([params]) => params.page)).toEqual([1, 2, 3])
  expect(wrapper.findAll('.watch')).toHaveLength(40)
  expect(intersect).toBeNull()
  expect(wrapper.find('[role="status"]').exists()).toBe(false)
})
it('keeps the existing entries and retries a failed page only on request', async () => {
  getViewingHistory.mockResolvedValueOnce({ items: firstPage(), total: 21 })
  mountPage()
  await flushPromises()
  getViewingHistory.mockRejectedValueOnce(new Error('offline'))
  intersect()
  await flushPromises()
  expect(intersect).toBeNull()
  expect(wrapper.findAll('.watch')).toHaveLength(20)
  getViewingHistory.mockResolvedValueOnce({ items: [sample(20)], total: 21 })
  await wrapper.find('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(getViewingHistory.mock.calls.map(([params]) => params.page)).toEqual([1, 2, 2])
  expect(wrapper.findAll('.watch')).toHaveLength(21)
  expect(intersect).toBeNull()
})
it('cancels a pending scroll on filter change and stops on an empty page', async () => {
  getViewingHistory.mockResolvedValueOnce({ items: firstPage(), total: 24 })
  mountPage()
  await flushPromises()
  let finish
  getViewingHistory.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
  intersect()
  getViewingHistory.mockResolvedValueOnce({ items: firstPage(), total: 22 })
  wrapper.vm.kind = 'episode'
  await flushPromises()
  expect(getViewingHistory.mock.calls[1][1].aborted).toBe(true)
  finish({ items: [sample(23)], total: 24 })
  await flushPromises()
  getViewingHistory.mockResolvedValueOnce({ items: [], total: 22 })
  intersect()
  await flushPromises()
  expect(getViewingHistory.mock.calls.map(([params]) => params.page)).toEqual([1, 2, 1, 2])
  expect(getViewingHistory.mock.lastCall[0].content_type).toBe('episode')
  expect(wrapper.findAll('.watch')).toHaveLength(20)
  expect(intersect).toBeNull()
})
it('fills the page after removing an entry and only removes after confirmation', async () => {
  const page = firstPage()
  getViewingHistory.mockResolvedValueOnce({ items: page, total: 22 })
  mountPage()
  await flushPromises()
  await wrapper.find('.remove').trigger('click')
  expect(deleteViewingHistoryItem).not.toHaveBeenCalled()
  deleteViewingHistoryItem.mockResolvedValueOnce({})
  await wrapper.vm.forget()
  expect(deleteViewingHistoryItem).toHaveBeenCalledWith('history-0')
  getViewingHistory.mockResolvedValueOnce({ items: [...page.slice(1), sample(20)], total: 21 })
  intersect()
  await flushPromises()
  expect(getViewingHistory.mock.lastCall[0].page).toBe(1)
  getViewingHistory.mockResolvedValueOnce({ items: [sample(21)], total: 21 })
  intersect()
  await flushPromises()
  expect(getViewingHistory.mock.lastCall[0].page).toBe(2)
  expect(wrapper.findAll('.watch')).toHaveLength(21)
  expect(wrapper.find('.secondary').text()).toContain('S01E02')
})

it('shows two plays of the same episode in the same minute as separate rows', async () => {
  const row = { ...sample(), play_count: 2 }
  getViewingHistory.mockResolvedValueOnce({
    items: [
      { ...row, play_number: 2, guid: 'latest' },
      { ...row, play_number: 1, is_completed: true, guid: 'earlier' },
    ],
    total: 2,
  })
  mountPage()
  await flushPromises()
  expect(wrapper.findAll('.watch').map((button) => button.attributes('data-couch-item'))).toEqual([
    'latest',
    'earlier',
  ])
  expect(wrapper.findAll('.play-number')).toHaveLength(2)
  expect(wrapper.findAll('.completed')).toHaveLength(1)
})
