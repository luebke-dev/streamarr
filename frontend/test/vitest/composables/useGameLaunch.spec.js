import { effectScope, ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useGameLaunch } from 'src/composables/useGameLaunch'
import { launchGameSession } from 'src/services/lightraysService'

vi.mock('src/services/lightraysService', () => ({ launchGameSession: vi.fn() }))
vi.mock('src/composables/useNativeGameStream', () => ({
  useNativeGameStream: () => ({}),
  usesNativeGameStream: () => false,
}))
vi.mock('src/utils/desktopPlatform', () => ({ isAndroidApp: () => true }))
vi.mock('src/utils/logger', () => ({ logger: { error: vi.fn() } }))

let scope, game, state
const dns = { code: 'UnknownHostException', message: 'Unable to resolve host "test"' }
beforeEach(() => {
  vi.useFakeTimers()
  launchGameSession.mockReset()
  scope = effectScope()
  state = { uuid: ref('game'), status: ref(), loading: ref(), errorMessage: ref(), t: (s) => s }
  game = scope.run(() => useGameLaunch(state))
})
afterEach(() => {
  scope.stop()
  vi.useRealTimers()
})

it('retries the same game once after Android DNS recovers', async () => {
  launchGameSession.mockRejectedValueOnce(dns).mockResolvedValueOnce({ session_id: 'ready' })
  const pending = game.launchGameStream('PC')
  await vi.advanceTimersByTimeAsync(2000)
  await pending
  expect(launchGameSession).toHaveBeenCalledTimes(2)
  expect(launchGameSession.mock.calls[0]).toEqual(launchGameSession.mock.calls[1])
  expect(game.gameSessionId.value).toBe('ready')
})

it('explains persistent name lookup failures', async () => {
  launchGameSession.mockRejectedValue({ cause: dns })
  const pending = game.launchGameStream()
  await vi.advanceTimersByTimeAsync(2000)
  await pending
  expect(launchGameSession).toHaveBeenCalledTimes(2)
  expect(state.errorMessage.value).toBe('playPage.gameHostUnresolved')
  expect(state.loading.value).toBe(false)
})

it('never retries a launch after leaving the page', async () => {
  launchGameSession.mockRejectedValue(dns)
  const pending = game.launchGameStream()
  await vi.advanceTimersByTimeAsync(50)
  scope.stop()
  await vi.advanceTimersByTimeAsync(2000)
  await pending
  expect(launchGameSession).toHaveBeenCalledTimes(1)
})

it.each([{ code: 'ETIMEDOUT' }, { response: { status: 409 } }, { response: { status: 502 } }])(
  'does not repeat a potentially delivered POST for %o',
  async (error) => {
    launchGameSession.mockRejectedValue(error)
    await game.launchGameStream()
    expect(launchGameSession).toHaveBeenCalledTimes(1)
    expect(state.status.value).toBe(error.response?.status === 409 ? 'downloading' : 'error')
  },
)

it('does not retry after the phone locks', async () => {
  launchGameSession.mockRejectedValue(dns)
  const pending = game.launchGameStream()
  await vi.advanceTimersByTimeAsync(50)
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  try {
    await vi.advanceTimersByTimeAsync(2000)
    await pending
    expect(launchGameSession).toHaveBeenCalledTimes(1)
    expect(state.loading.value).toBe(false)
  } finally {
    hidden.mockRestore()
  }
})

it('uses the full Android screen before rotation and respects per-device overrides', async () => {
  vi.stubGlobal('screen', { width: 524, height: 1166 })
  vi.stubGlobal('devicePixelRatio', 2.0625)
  try {
    launchGameSession.mockResolvedValue({ session_id: 'ready' })
    await game.launchGameStream()
    expect(launchGameSession.mock.calls[0][1]).toMatchObject({
      width: 2404,
      height: 1080,
      fps: 60,
      bitrateKbps: 10000,
    })
    const { writePreferences } = await import('src/utils/gamePreferences')
    writePreferences({ resolution: '1920x1080', fps: 90, bitrate: 25 })
    await game.launchGameStream()
    expect(launchGameSession.mock.calls[1][1]).toMatchObject({
      width: 1920,
      height: 1080,
      fps: 90,
      bitrateKbps: 25000,
    })
  } finally {
    vi.unstubAllGlobals()
    localStorage.clear()
  }
})
