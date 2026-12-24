import { expect, it, vi } from 'vitest'
import { Notify } from 'quasar'
import { nextTick, reactive } from 'vue'
import { localGameSession, watchAndroidGames } from 'src/features/gaming/sessions/gameSessions'

const api = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('quasar', () => ({ Notify: { create: vi.fn() } }))
const t = (key) => 'localized:' + key
vi.mock('src/platform/authStorage', () => ({
  getServerUrl: () => 'https://test.local',
}))
vi.mock('src/shared/utils/logger', () => ({ logger: {} }))

it.each([true, false])(
  'registers on login and restored sessions (already signed in: %s)',
  async (signedIn) => {
    const player = { addListener: vi.fn(), watchGames: vi.fn().mockResolvedValue() }
    vi.stubGlobal('Capacitor', { Plugins: { StreamarrPlayer: player } })
    const auth = reactive({
      initialized: true,
      isLoggedIn: signedIn,
      user: { guid: 'one' },
      accessToken: 'access',
      gamingEnabled: true,
    })
    const oldKeys = ['gamePush', 'mediaPush'].map((key) =>
      JSON.stringify([key, 'https://test.local', 'one']),
    )
    for (const key of oldKeys) localStorage.setItem(key, '0')
    const stop = watchAndroidGames({}, auth, t)
    try {
      if (!signedIn) {
        expect(player.watchGames).toHaveBeenLastCalledWith({})
        auth.isLoggedIn = true
        await nextTick()
      }
      expect(player.watchGames).toHaveBeenLastCalledWith(
        expect.objectContaining({ owner: 'one', push: true, gamePush: true, mediaPush: true }),
      )
      auth.gamingEnabled = false
      await nextTick()
      expect(player.watchGames).toHaveBeenLastCalledWith(
        expect.objectContaining({ games: false, push: true, gamePush: false, mediaPush: true }),
      )
      auth.user.guid = 'two'
      auth.gamingEnabled = true
      auth.accessToken = 'new-token'
      await nextTick()
      expect(player.watchGames).toHaveBeenLastCalledWith(
        expect.objectContaining({
          owner: 'two',
          token: 'new-token',
          push: true,
          gamePush: true,
          mediaPush: true,
        }),
      )
      auth.isLoggedIn = false
      await nextTick()
      expect(player.watchGames).toHaveBeenLastCalledWith({})
    } finally {
      stop()
      for (const key of oldKeys) localStorage.removeItem(key)
      vi.unstubAllGlobals()
    }
  },
)

it('opens review channels only on the correct account and with the current role', async () => {
  const player = { addListener: vi.fn(), watchGames: vi.fn().mockResolvedValue() }
  vi.stubGlobal('Capacitor', { Plugins: { StreamarrPlayer: player } })
  const router = { isReady: vi.fn(), push: vi.fn() }
  const auth = reactive({
    initialized: true,
    isLoggedIn: true,
    user: { guid: 'one' },
    isSuperuser: false,
  })
  const stop = watchAndroidGames(router, auth, t)
  try {
    const [, act] = player.addListener.mock.calls.find(([name]) => name === 'gameSession')
    const open = (topic, owner = 'one') => act({ owner, mode: 'inbox', topic })
    await open('issues', 'other')
    await open('admin_requests')
    await open('admin_issues')
    await open('../settings')
    expect(router.push).not.toHaveBeenCalled()
    await open('requests')
    await open('issues')
    auth.isSuperuser = true
    await open('admin_requests')
    await open('admin_issues')
    await open('admin_users')
    expect(router.push.mock.calls).toEqual([
      ['/requests'],
      ['/issues'],
      ['/admin/requests'],
      ['/admin/issues'],
    ])
  } finally {
    stop()
    vi.unstubAllGlobals()
  }
})

it('rechecks Android actions and never replaces an active game with another session', async () => {
  const player = { addListener: vi.fn(), watchGames: vi.fn().mockResolvedValue() }
  vi.stubGlobal('Capacitor', { Plugins: { StreamarrPlayer: player } })
  const router = { isReady: vi.fn(), push: vi.fn() }
  const auth = reactive({ initialized: true, isLoggedIn: true, user: { guid: 'one' } })
  const stop = watchAndroidGames(router, auth, t)
  try {
    const [, act] = player.addListener.mock.calls.find(([name]) => name === 'gameSession')
    const row = { session_id: 'parked', media_id: 'game', devices: 0 }
    const action = { session_id: 'parked', owner: 'one', mode: 'takeover' }
    api.get.mockResolvedValue({ data: [row] })
    localGameSession.value = 'playing'
    await act(action)
    expect(router.push).not.toHaveBeenCalled()
    localGameSession.value = ''
    await act(action)
    expect(router.push).toHaveBeenCalledWith({
      path: '/play/game',
      query: { type: 'game', session: 'parked', mode: 'join' },
    })
    row.devices = 2
    await act(action)
    expect(router.push).toHaveBeenCalledOnce()
    api.get.mockRejectedValueOnce(new Error('offline'))
    await act(action)
    expect(Notify.create).toHaveBeenLastCalledWith({
      type: 'negative',
      message: 'localized:playPage.gameSessionUnavailable',
    })
    router.push.mockRejectedValueOnce(new Error('offline'))
    await act({ owner: 'one', mode: 'inbox', topic: 'issues' })
    expect(Notify.create).toHaveBeenLastCalledWith({
      type: 'negative',
      message: 'localized:inbox.error',
    })
  } finally {
    localGameSession.value = ''
    stop()
    vi.unstubAllGlobals()
  }
})
