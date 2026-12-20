import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import ViewingHistoryPage from 'src/pages/ViewingHistoryPage.vue'
import { getViewingHistory, deleteViewingHistoryItem } from 'src/services/userMediaService'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('src/services/userMediaService', () => ({
  getViewingHistory: vi.fn(),
  deleteViewingHistoryItem: vi.fn(),
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ locale: { value: 'en-US' }, t: (key) => key }) }))
vi.mock('src/components/ArtworkImage.vue', () => ({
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

let wrapper
function mountPage() {
  wrapper = mount(ViewingHistoryPage, {
    global: { stubs: { QPage: { template: '<div><slot /></div>' } } },
  })
}
afterEach(() => {
  wrapper?.unmount()
  vi.clearAllMocks()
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
it('fills the page after removing an entry and only removes after confirmation', async () => {
  const page = Array.from({ length: 20 }, (_, i) => sample(i))
  getViewingHistory.mockResolvedValueOnce({ items: page, total: 22 })
  mountPage()
  await flushPromises()
  await wrapper.find('.remove').trigger('click')
  expect(deleteViewingHistoryItem).not.toHaveBeenCalled()
  deleteViewingHistoryItem.mockResolvedValueOnce({})
  await wrapper.vm.forget()
  expect(deleteViewingHistoryItem).toHaveBeenCalledWith('history-0')
  getViewingHistory.mockResolvedValueOnce({ items: [...page.slice(1), sample(20)], total: 21 })
  await wrapper.vm.load()
  expect(getViewingHistory.mock.lastCall[0].page).toBe(1)
  getViewingHistory.mockResolvedValueOnce({ items: [sample(21)], total: 21 })
  await wrapper.vm.load()
  expect(getViewingHistory.mock.lastCall[0].page).toBe(2)
  expect(wrapper.findAll('.watch')).toHaveLength(21)
  expect(wrapper.find('.secondary').text()).toContain('S01E02')
})
