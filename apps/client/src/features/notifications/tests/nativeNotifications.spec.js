import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
const api = vi.hoisted(() => ({ get: vi.fn() }))
import { invoke } from '@tauri-apps/api/core'
import { Notify } from 'quasar'
import { isAndroidApp } from 'src/platform/runtime'
import { watchDesktopGames } from 'src/features/gaming/sessions/gameSessions'
import { watchNativeInbox } from 'src/features/notifications/nativeNotifications'

vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))
vi.mock('quasar', () => ({ Notify: { create: vi.fn() } }))
vi.mock('src/platform/authStorage', () => ({ getServerUrl: () => 'https://test.example' }))
vi.mock('src/platform/runtime', () => ({ isAndroidApp: vi.fn(), isDesktopApp: () => true }))

const auth = reactive({ initialized: true, isLoggedIn: true, user: { guid: 'me' } })
const ws = {
  onGlobalEvent: vi.fn(),
  offGlobalEvent: vi.fn(),
  onReconnected: vi.fn(),
  offReconnected: vi.fn(),
}
const notifyInbox = vi.fn()
let stop
beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('Capacitor', { Plugins: { StreamarrPlayer: { notifyInbox } } })
  auth.isLoggedIn = true
  auth.isSuperuser = false
  localStorage.clear()
})
afterEach(() => {
  stop?.()
  vi.resetAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('delivers new messages once on Android, excluding old, read and native game alerts', async () => {
  isAndroidApp.mockReturnValue(true)
  const rows = [{ guid: 'old', created_at: '2026-01-01T10:00:00Z' }]
  api.get.mockImplementation(async (path) => {
    if (path.endsWith('/')) return { data: rows }
    const extra_data = path.endsWith('idle')
      ? JSON.stringify({ kind: 'idle_game', session_id: 's', media_id: 'm' })
      : null
    return { data: { subject: 'Hello', message: 'Private', extra_data } }
  })
  stop = watchNativeInbox(auth, ws)
  await flushPromises()
  expect(notifyInbox).not.toHaveBeenCalled()
  const changed = ws.onGlobalEvent.mock.calls[0][1]
  for (const guid of ['message', 'idle', 'read'])
    rows.unshift({ guid, created_at: '2026-01-01T10:00:01Z', read_at: guid === 'read' })
  changed()
  await vi.advanceTimersByTimeAsync(201)
  ws.onReconnected.mock.calls[0][0]()
  await vi.advanceTimersByTimeAsync(201)
  expect(notifyInbox).toHaveBeenCalledExactlyOnceWith({
    title: 'Hello',
    body: 'Private',
    id: 'message',
  })
  expect(invoke).not.toHaveBeenCalled()
  expect(JSON.stringify(localStorage)).not.toContain('Private')
  auth.isLoggedIn = false
  expect(ws.offGlobalEvent).toHaveBeenCalledWith('inbox_changed', changed)
})

it.each([true, false])(
  'keeps review channels separate and rechecks the admin role (%s)',
  async (admin) => {
    auth.isSuperuser = admin
    isAndroidApp.mockReturnValue(true)
    const rows = []
    api.get.mockImplementation(async (path) => {
      if (path.endsWith('/')) return { data: rows }
      return {
        data: {
          subject: 'Update',
          message: 'Example',
          extra_data: JSON.stringify({ review: path.split('/').pop() }),
        },
      }
    })
    stop = watchNativeInbox(auth, ws)
    await flushPromises()
    const topics = ['issues', 'requests', 'admin_issues', 'admin_requests']
    for (const guid of topics) rows.push({ guid, created_at: '2026-03-26T10:00:01Z' })
    ws.onGlobalEvent.mock.calls[0][1]()
    await vi.advanceTimersByTimeAsync(201)
    ws.onReconnected.mock.calls[0][0]()
    await vi.advanceTimersByTimeAsync(201)
    const expected = admin ? topics : topics.slice(0, 2)
    expect(notifyInbox).toHaveBeenCalledTimes(expected.length)
    for (const topic of expected) {
      expect(notifyInbox).toHaveBeenCalledWith({
        title: 'Update',
        body: 'Example',
        id: topic,
        topic,
        owner: 'me',
      })
    }
  },
)

it('drops in-flight inbox details after logout', async () => {
  let finish
  api.get
    .mockResolvedValueOnce({ data: [] })
    .mockResolvedValueOnce({ data: [{ guid: 'one', created_at: '2026-02-01T11:00:00Z' }] })
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
  stop = watchNativeInbox(auth, ws)
  await flushPromises()
  ws.onGlobalEvent.mock.calls[0][1]()
  await vi.advanceTimersByTimeAsync(201)
  auth.isLoggedIn = false
  finish({ data: { subject: 'Title', message: 'Body' } })
  await flushPromises()
  expect(invoke).not.toHaveBeenCalled()
})

it('uses Linux native game actions in the foreground and revalidates the target', async () => {
  const router = { push: vi.fn() }
  const row = { session_id: 'sid', media_id: 'game', title: 'Game', devices: 1 }
  api.get.mockResolvedValue({ data: [row] })
  invoke.mockResolvedValue('join')
  stop = watchDesktopGames(
    router,
    auth,
    async () => true,
    (key) => key,
  )
  await vi.advanceTimersByTimeAsync(10)
  expect(invoke).toHaveBeenCalledWith(
    'notify_native',
    expect.objectContaining({
      title: 'Game',
      join: 'viewingHistory.joinGame',
      takeover: 'viewingHistory.takeOverGame',
    }),
  )
  expect(Notify.create).not.toHaveBeenCalled()
  expect(api.get).toHaveBeenCalledTimes(2)
  expect(router.push).toHaveBeenCalledWith(expect.objectContaining({ path: '/play/game' }))
})
