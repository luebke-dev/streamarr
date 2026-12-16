import { afterEach, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { useDashboard } from 'src/pages/admin/useDashboard'
import { listAdminGames } from 'src/services/lightraysService'
import * as api from 'src/services/acquisitionAdminService'

vi.mock('src/services/lightraysService', () => ({ listAdminGames: vi.fn(async () => []) }))
vi.mock('src/services/acquisitionAdminService', () => ({
  getDashboardSummary: vi.fn(async () => ({ users: 83 })),
  getOnlineUsers: vi.fn(async () => ({ count: 2 })),
  listDownloads: vi.fn(async () => []),
  listSessions: vi.fn(async () => ({ sessions: [] })),
  getDownloadOverview: vi.fn(async () => ({ paused: true, jobs: [] })),
  pauseDownloadQueue: vi.fn(),
  resumeDownloadQueue: vi.fn(),
}))
vi.mock('src/utils/logger', () => ({ logger: { warn: vi.fn() } }))
let wrapper
async function start() {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  wrapper = mount({ setup: useDashboard, render: () => null })
  await flushPromises()
  return wrapper.vm
}
afterEach(() => {
  wrapper.unmount()
  vi.restoreAllMocks()
  vi.clearAllMocks()
  vi.useRealTimers()
})
it('loads bounded previews, isolates partial failures and keeps the last good state', async () => {
  api.getOnlineUsers.mockRejectedValueOnce(new Error('offline'))
  const vm = await start()
  expect(vm.failures).toEqual(['online'])
  expect(vm.data.summary.users).toBe(83)
  expect(api.getDownloadOverview).toHaveBeenCalledWith(5)
  expect(api.listDownloads).toHaveBeenCalledWith(5)
  api.getDashboardSummary.mockRejectedValueOnce(new Error('timeout'))
  await vm.refresh()
  expect(vm.failures).toEqual(['summary'])
  expect(vm.data.summary.users).toBe(83)
  expect(vm.data.online.count).toBe(2)
})
it('pauses polling while hidden, coalesces slow calls and stops on unmount', async () => {
  let finish
  api.getDownloadOverview.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  await start()
  await vi.advanceTimersByTimeAsync(10000)
  expect(api.getDownloadOverview).toHaveBeenCalledTimes(1)
  finish({ jobs: [] })
  await flushPromises()
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  await vi.advanceTimersByTimeAsync(60000)
  expect(api.getDownloadOverview).toHaveBeenCalledTimes(1)
  expect(api.listDownloads).toHaveBeenCalledTimes(1)
  wrapper.unmount()
  expect(vi.getTimerCount()).toBe(0)
})
it('reports partial control failures and reads back the new queue state', async () => {
  const vm = await start()
  api.resumeDownloadQueue.mockResolvedValueOnce({ downloaders: [{ ok: false }] })
  api.getDownloadOverview.mockResolvedValueOnce({ paused: false, jobs: [] })
  await vm.toggleQueue()
  expect(vm.controlFailed).toBe(true)
  expect(vm.data.queue.paused).toBe(false)
})

it('refreshes game diagnostics and keeps media sessions available on a gaming outage', async () => {
  listAdminGames.mockResolvedValueOnce([{ session_id: 'game1' }])
  const vm = await start()
  expect(vm.data.games).toHaveLength(1)
  listAdminGames.mockRejectedValueOnce(new Error('offline'))
  await vi.advanceTimersByTimeAsync(5000)
  expect(vm.failures).toEqual(['games'])
  expect(vm.data.sessions.sessions).toEqual([])
  await vi.advanceTimersByTimeAsync(5000)
  expect(vm.data.games).toEqual([])
  expect(vm.failures).toEqual([])
})
