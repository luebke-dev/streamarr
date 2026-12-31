import { afterEach, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { useDashboard } from 'src/features/admin/dashboard/useDashboard'
import { getActivePlaybacks, getSystemMonitor } from 'src/features/admin/system/systemAdminService'
import * as api from 'src/features/admin/acquisition/acquisitionAdminService'

const events = vi.hoisted(() => ({ on: vi.fn(), off: vi.fn() }))
vi.mock('src/shared/api/useWebSocket', async () => {
  const { ref } = await import('vue')
  return { useWebSocket: () => ({ on: events.on, isConnected: ref(false) }) }
})
vi.mock('src/features/admin/system/systemAdminService', () => ({
  getActivePlaybacks: vi.fn(async () => ({ sessions: [] })),
  getSystemMonitor: vi.fn(async () => ({ history: [] })),
}))
vi.mock('src/features/admin/acquisition/acquisitionAdminService', () => ({
  getDashboardSummary: vi.fn(async () => ({ users: 83 })),
  getOnlineUsers: vi.fn(async () => ({ count: 2 })),
  listDownloads: vi.fn(async () => []),
  getDownloadOverview: vi.fn(async () => ({ paused: true, jobs: [] })),
  pauseDownloadQueue: vi.fn(),
  resumeDownloadQueue: vi.fn(),
}))
vi.mock('src/shared/utils/logger', () => ({ logger: { warn: vi.fn() } }))
let wrapper
async function start() {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] })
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
  expect(api.getDownloadOverview).toHaveBeenCalledOnce()
  expect(api.listDownloads).not.toHaveBeenCalled()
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
  expect(api.listDownloads).not.toHaveBeenCalled()
  wrapper.unmount()
  expect(vi.getTimerCount()).toBe(0)
})
it('keeps only ongoing transfers and drops them if the live query fails', async () => {
  api.getDownloadOverview.mockResolvedValueOnce({
    jobs: [
      'queued',
      'paused',
      'completed',
      'downloading',
      'in_progress',
      'failed',
      'importing',
    ].map((status) => ({ status })),
  })
  const vm = await start()
  expect(vm.jobs.map((job) => job.status)).toEqual(['downloading', 'in_progress'])
  api.getDownloadOverview.mockRejectedValueOnce(new Error('offline'))
  await vm.refresh()
  expect(vm.jobs).toEqual([])
})

it('polls one playback list and clears stale rows on failure', async () => {
  getActivePlaybacks.mockResolvedValueOnce({ sessions: [{ kind: 'game', session_id: 'g' }] })
  const vm = await start()
  expect(vm.data.sessions.sessions).toHaveLength(1)
  getActivePlaybacks.mockRejectedValueOnce(new Error('offline'))
  await vi.advanceTimersByTimeAsync(5000)
  expect(vm.failures).toEqual(['sessions'])
  expect(vm.data.sessions).toBeUndefined()
  await vi.advanceTimersByTimeAsync(5000)
  expect(vm.data.sessions.sessions).toEqual([])
  expect(vm.failures).toEqual([])
})

it('refreshes only the latest system reading independently of idle or failed players', async () => {
  const vm = await start()
  expect(getSystemMonitor).toHaveBeenCalledWith({ latest: true })
  expect(vm.data.sessions.sessions).toEqual([])
  await vi.advanceTimersByTimeAsync(10000)
  expect(getSystemMonitor).toHaveBeenCalledOnce()
  getActivePlaybacks.mockRejectedValueOnce(new Error('offline'))
  await vi.advanceTimersByTimeAsync(5000)
  expect(vm.data.sessions).toBeUndefined()
  expect(getSystemMonitor).toHaveBeenCalledTimes(2)
  expect(vm.data.resources.history).toEqual([])
  getSystemMonitor.mockRejectedValueOnce(new Error('host down'))
  await vm.refresh()
  expect(vm.data.resources).toBeUndefined()
  expect(vm.failures).toEqual(['resources'])
  expect(vm.data.sessions.sessions).toEqual([])
})

it('combines catalog counts and indexed storage without counting episodes as shows', async () => {
  api.getDashboardSummary.mockResolvedValueOnce({
    catalog: { MOVIES: 4, SHOWS: 2, GAMES: 1 },
    indexed_bytes: { MOVIES: 50, SHOWS: 5, EPISODES: 40, SEASONS: 3, EXTRA: 2 },
  })
  const vm = await start()
  expect(vm.indexedTotal).toBe(100)
  expect(vm.catalog.map(({ key, count, size }) => [key, count, size])).toEqual([
    ['movies', 4, 50],
    ['shows', 2, 48],
    ['games', 1, 0],
    ['tracks', 0, 0],
    ['books', 0, 0],
    ['other', null, 2],
  ])
  expect(vm.catalog.at(-1).path).toBeUndefined()
})

it('distinguishes missing data from an empty catalog', async () => {
  api.getDashboardSummary.mockRejectedValueOnce(new Error('offline'))
  const vm = await start()
  expect(vm.indexedTotal).toBeNull()
  expect(vm.catalog.every((row) => row.size === null && row.count === null)).toBe(true)
  api.getDashboardSummary.mockResolvedValueOnce({ catalog: {}, indexed_bytes: {} })
  await vm.refresh()
  expect(vm.indexedTotal).toBe(0)
  expect(vm.catalog).toHaveLength(5)
  expect(vm.catalog.every((row) => row.size === 0 && row.count === 0)).toBe(true)
})

it('coalesces live admin events and unsubscribes when leaving the dashboard', async () => {
  events.on.mockReturnValue(events.off)
  await start()
  const [event, callback] = events.on.mock.lastCall
  expect(event).toBe('admin_playbacks_changed')
  const count = getActivePlaybacks.mock.calls.length
  callback()
  callback()
  await vi.advanceTimersByTimeAsync(300)
  expect(getActivePlaybacks).toHaveBeenCalledTimes(count + 1)
  wrapper.unmount()
  expect(events.off).toHaveBeenCalledOnce()
})

it('shows availability by platform only on games and counts storage once', async () => {
  const games = { pc: 13, retro: 10477, other: 0 }
  api.getDashboardSummary.mockResolvedValueOnce({
    catalog: { GAMES: 10493 },
    catalog_with_files: { GAMES: 10477 },
    catalog_bytes: { GAMES: 123 },
    available_games: games,
  })
  const vm = await start()
  expect(vm.catalog.filter((row) => row.games)).toMatchObject([{ key: 'games', games, size: 123 }])
  expect(vm.indexedTotal).toBe(123)
})

it('renders the same post-processing metrics as the downloads page without changing actions', async () => {
  api.getDownloadOverview.mockResolvedValueOnce({
    jobs: [
      {
        id: 'a',
        status: 'downloading',
        progress: 92.15,
        speed_bps: 999,
        processing: { phase: 'extracting', processed_bytes: 100, total_bytes: 400, progress: 25 },
      },
      { id: 'b', status: 'downloading', progress: 30, speed_bps: 2048 },
    ],
  })
  const vm = await start()
  expect(vm.jobs[0]).toMatchObject({
    status: 'downloading',
    phase: 'extracting',
    progress: 25,
    downloaded_bytes: 100,
    total_bytes: 400,
    speed_bps: 0,
  })
  expect(vm.jobs[1]).toMatchObject({ progress: 30, speed_bps: 2048 })
  expect(vm.data.queue.jobs[0].progress).toBe(92.15)
})
