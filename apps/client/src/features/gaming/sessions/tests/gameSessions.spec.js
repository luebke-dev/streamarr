import { afterEach, expect, it, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
const api = vi.hoisted(() => ({ get: vi.fn() }))
import { Notify } from 'quasar'
import {
  canJoinGame,
  gameRoute,
  companionForSession,
  localGameSession,
  watchDesktopGames,
} from 'src/features/gaming/sessions/gameSessions'

vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('quasar', () => ({ Notify: { create: vi.fn() } }))
vi.mock('src/platform/authStorage', () => ({ getServerUrl: () => '' }))
vi.mock('src/shared/utils/logger', () => ({ logger: { warn: vi.fn() } }))

it('carries only a valid local seat count through a couch resume', () => {
  const row = { media_id: 'game', session_id: 'id', parked: true }
  expect(gameRoute({ ...row, local_pads: 3 }).query.pads).toBe('3')
  for (const local_pads of [undefined, 1, 5, '2']) {
    expect(gameRoute({ ...row, local_pads }).query.pads).toBeUndefined()
  }
})

let stop
afterEach(() => {
  stop?.()
  vi.restoreAllMocks()
  vi.clearAllMocks()
  vi.useRealTimers()
  localGameSession.value = ''
})

it.each([
  [true, false, false, 8.5, 50.75],
  [true, true, false, 8.5, 42.25],
  [true, false, true, 8.5, 42.25],
  [true, false, false, 32, 42.25],
  [false, false, false, 8, 42.25],
])(
  'restores only fresh live takeovers %s paused %s parked %s age %s',
  async (takeover, paused, parked, age, expected) => {
    api.get.mockResolvedValue({
      data: [
        {
          session_id: 's',
          context: { media_age_seconds: age, media: { position: 42.25, paused, parked } },
        },
      ],
    })
    expect((await companionForSession('s', takeover)).position).toBe(expected)
  },
)
it('suppresses local sessions and repeat alerts and validates the account on click', async () => {
  vi.useFakeTimers()
  vi.spyOn(document, 'hasFocus').mockReturnValue(true)
  const auth = reactive({ initialized: true, isLoggedIn: true, user: { guid: 'a' } })
  const row = {
    session_id: 's',
    media_id: 'g',
    title: 'Game',
    devices: 1,
    inactivity_minutes: 30,
    input_idle_seconds: 0,
  }
  localGameSession.value = 'local'
  api.get.mockResolvedValue({ data: [row, { ...row, session_id: 'local' }] })
  const router = { push: vi.fn() }
  stop = watchDesktopGames(
    router,
    auth,
    async () => true,
    (k) => k,
  )
  await vi.advanceTimersByTimeAsync(30000)
  expect(Notify.create).toHaveBeenCalledTimes(1)
  localGameSession.value = ''
  api.get.mockResolvedValue({ data: [row] })
  row.input_idle_seconds = 1800
  await vi.advanceTimersByTimeAsync(30000)
  expect(Notify.create).toHaveBeenCalledTimes(2)
  const takeover = Notify.create.mock.calls[1][0].actions[1].handler
  await takeover()
  expect(router.push).toHaveBeenCalledWith({
    path: '/play/g',
    query: { session: 's', mode: 'takeover', type: 'game' },
  })
  auth.isLoggedIn = false
  await nextTick()
  await takeover()
  expect(router.push).toHaveBeenCalledTimes(1)
})

it('dismisses the takeover prompt on joining and stays quiet even if another device joins', async () => {
  vi.useFakeTimers()
  vi.spyOn(document, 'hasFocus').mockReturnValue(true)
  const dismiss = vi.fn()
  Notify.create.mockReturnValueOnce(dismiss)
  const row = { session_id: 'game', devices: 1, input_idle_seconds: 0, inactivity_minutes: 30 }
  api.get.mockResolvedValue({ data: [row] })
  stop = watchDesktopGames(
    {},
    reactive({ initialized: true, isLoggedIn: true, user: { guid: 'a' } }),
    async () => true,
    (k) => k,
  )
  await vi.advanceTimersByTimeAsync(1)
  expect(Notify.create).toHaveBeenCalledTimes(1)
  localGameSession.value = 'game'
  expect(dismiss).toHaveBeenCalledOnce()
  row.devices = 2
  row.input_idle_seconds = 2000
  await vi.advanceTimersByTimeAsync(30000)
  expect(Notify.create).toHaveBeenCalledTimes(1)
})

it('only offers a new connection to parked or single-device games', () => {
  expect(canJoinGame({ devices: 0 })).toBe(true)
  expect(canJoinGame({ devices: 1 })).toBe(true)
  for (const devices of [2, 3, -1, null, undefined]) {
    expect(canJoinGame({ devices })).toBe(false)
  }
  expect(canJoinGame(null)).toBe(false)
})

it('removes a desktop invitation once the remote game ends', async () => {
  vi.useFakeTimers()
  vi.spyOn(document, 'hasFocus').mockReturnValue(true)
  const auth = reactive({ initialized: true, isLoggedIn: true, user: { guid: 'a' } })
  const dismiss = vi.fn()
  Notify.create.mockReturnValueOnce(dismiss)
  api.get.mockResolvedValueOnce({ data: [{ session_id: 's', media_id: 'g', devices: 1 }] })
  api.get.mockResolvedValue({ data: [] })
  stop = watchDesktopGames(
    {},
    auth,
    async () => true,
    (key) => key,
  )
  await vi.advanceTimersByTimeAsync(15000)
  expect(api.get).toHaveBeenCalledWith('/api/coordinator/sessions', { params: { previews: false } })
  expect(dismiss).toHaveBeenCalledTimes(1)
})
