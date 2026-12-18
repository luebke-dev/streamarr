import { expect, it, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { watchAndroidGames } from 'src/services/gameSessions'

vi.mock('boot/axios', () => ({ api: {} }))
vi.mock('quasar', () => ({ Notify: {} }))
vi.mock('src/utils/authStorage', () => ({
  getServerUrl: () => 'https://test.local',
}))
vi.mock('src/utils/logger', () => ({ logger: {} }))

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
    const stop = watchAndroidGames({}, auth)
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
