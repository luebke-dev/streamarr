import { expect, it, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { watchAndroidGames, setGamePush, setMediaPush } from 'src/services/gameSessions'

vi.mock('boot/axios', () => ({ api: {} }))
vi.mock('quasar', () => ({ Notify: {} }))
vi.mock('src/utils/authStorage', () => ({
  getConfiguredServerUrl: () => 'https://test.local',
  getServerUrl: () => 'https://test.local',
}))
vi.mock('src/utils/logger', () => ({ logger: {} }))

it('scopes opt-in to a server and user, and clears native state on logout', async () => {
  const player = { addListener: vi.fn(), watchGames: vi.fn().mockResolvedValue() }
  vi.stubGlobal('Capacitor', { Plugins: { StreamarrPlayer: player } })
  const auth = reactive({
    initialized: true,
    isLoggedIn: true,
    user: { guid: 'one' },
    accessToken: 'access',
  })
  const stop = watchAndroidGames({}, auth)
  try {
    expect(player.watchGames).toHaveBeenLastCalledWith(expect.objectContaining({ push: false }))
    setMediaPush(true)
    await nextTick()
    expect(player.watchGames).toHaveBeenLastCalledWith(
      expect.objectContaining({ push: true, mediaPush: true, gamePush: false }),
    )
    setGamePush(true)
    await nextTick()
    expect(player.watchGames).toHaveBeenLastCalledWith(expect.objectContaining({ push: true }))
    auth.user.guid = 'two'
    await nextTick()
    expect(player.watchGames).toHaveBeenLastCalledWith(
      expect.objectContaining({ owner: 'two', push: false, mediaPush: false }),
    )
    auth.user.guid = 'one'
    await nextTick()
    expect(player.watchGames).toHaveBeenLastCalledWith(expect.objectContaining({ push: true }))
    auth.isLoggedIn = false
    await nextTick()
    expect(player.watchGames).toHaveBeenLastCalledWith({})
  } finally {
    stop()
    localStorage.removeItem(JSON.stringify(['gamePush', 'https://test.local', 'one']))
    localStorage.removeItem(JSON.stringify(['mediaPush', 'https://test.local', 'one']))
    vi.unstubAllGlobals()
  }
})
