import { effectScope, ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useGameLaunch } from 'src/features/gaming/sessions/useGameLaunch'
import {
  attachGameSession,
  getGamePlatforms,
  launchGameSession,
} from 'src/features/gaming/sessions/coordinatorService'

vi.mock('src/features/gaming/sessions/coordinatorService', () => ({
  attachGameSession: vi.fn(),
  getGamePlatforms: vi.fn(),
  launchGameSession: vi.fn(),
  gamePreflight: vi.fn(),
}))
const native = vi.hoisted(() => ({ start: vi.fn(), enabled: false }))
vi.mock('src/features/gaming/streaming/useNativeGameStream', () => ({
  useNativeGameStream: () => native,
  usesNativeGameStream: () => native.enabled,
}))
vi.mock('src/platform/runtime', () => ({
  isAndroidApp: () => true,
  isDesktopApp: () => false,
}))
vi.mock('src/shared/utils/logger', () => ({ logger: { error: vi.fn() } }))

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

it.each([false, true])(
  'preserves active profiles without waiting for a ROM download (native %s)',
  async (enabled) => {
    native.enabled = enabled
    try {
      if (enabled) native.start.mockResolvedValueOnce({ errorStatus: 423 })
      else launchGameSession.mockRejectedValueOnce({ response: { status: 423 } })
      await game.launchGameStream()
      expect(state.status.value).toBe('error')
      expect(state.errorMessage.value).toBe('playPage.gameProfileBusy')
    } finally {
      native.enabled = false
    }
  },
)

it('leaves the new title loading when the last desktop launch resolves late', async () => {
  native.enabled = true
  try {
    native.start.mockImplementationOnce(async () => {
      state.uuid.value = 'other-game'
      state.status.value = 'loading'
      state.loading.value = true
      return { running: true, sessionId: 'old-session' }
    })
    await game.launchGameStream()
    expect(state.status.value).toBe('loading')
    expect(state.loading.value).toBe(true)
  } finally {
    native.enabled = false
  }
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
      bitrateKbps: 26000,
    })
    const { writePreferences } = await import('src/features/gaming/sessions/gamePreferences')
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

it.each(['takeover', 'join'])(
  'attaches via %s without launching or picking a platform',
  async (mode) => {
    const request = { session_id: 'running', mode }
    game = scope.run(() => useGameLaunch({ ...state, attachment: () => request }))
    attachGameSession.mockResolvedValueOnce({ session_id: 'running', ws_ticket: 'new' })
    expect(await game.fetchGamePlatforms()).toEqual([])
    await game.launchGameStream()
    expect(attachGameSession).toHaveBeenCalledWith(
      'game',
      expect.objectContaining({
        ...request,
        width: expect.any(Number),
        height: expect.any(Number),
      }),
    )
    expect(game.gameSessionId.value).toBe('running')
    expect(launchGameSession).not.toHaveBeenCalled()
    attachGameSession.mockRejectedValueOnce({ response: { status: 409 } })
    await game.launchGameStream()
    expect(state.status.value).toBe('error')
    expect(launchGameSession).not.toHaveBeenCalled()
  },
)

it.each(['join', 'takeover'])('keeps desktop %s in the native window', async (mode) => {
  native.enabled = true
  try {
    native.start.mockResolvedValue({ running: true })
    attachGameSession.mockClear()
    const target = { session_id: 'existing', mode }
    const desktop = scope.run(() => useGameLaunch({ ...state, attachment: () => target }))
    await desktop.launchGameStream()
    expect(native.start).toHaveBeenLastCalledWith('game', null, 'existing', mode)
    expect(attachGameSession).not.toHaveBeenCalled()
    expect(state.status.value).toBe('native-game-streaming')
  } finally {
    native.enabled = false
  }
})

it('checks Link before allocating a game and starts below the saved bitrate', async () => {
  const { setServerUrl } = await import('src/platform/authStorage')
  const { gamePreflight } = await import('src/features/gaming/sessions/coordinatorService')
  setServerUrl('https://' + 'b'.repeat(32) + '.link.streamarr.luebke.dev')
  localStorage.setItem('streamarr.desktop.game.v1', JSON.stringify({ bitrate: 58, adaptive: true }))
  gamePreflight.mockResolvedValue([{ urls: 'turn:relay.example:3478' }])
  vi.stubGlobal(
    'RTCPeerConnection',
    class {
      createDataChannel() {}
      async createOffer() {
        return {}
      }
      async setLocalDescription() {
        this.onicecandidate({ candidate: { type: 'relay' } })
      }
      close() {}
    },
  )
  launchGameSession.mockResolvedValue({ session_id: 'game' })
  try {
    await game.launchGameStream()
    expect(gamePreflight).toHaveBeenCalledWith('game')
    expect(gamePreflight.mock.invocationCallOrder[0]).toBeLessThan(
      launchGameSession.mock.invocationCallOrder[0],
    )
    expect(launchGameSession).toHaveBeenCalledWith(
      'game',
      expect.objectContaining({ bitrateKbps: 8000 }),
    )
  } finally {
    localStorage.clear()
    vi.unstubAllGlobals()
  }
})

it('uses the single-session resolution without changing the saved default', async () => {
  const prior = localStorage.getItem('streamarr.desktop.game.v1')
  launchGameSession.mockResolvedValueOnce({ session_id: 'ready' })
  game.selectedResolution.value = '2560x1440'
  await game.launchGameStream('PC')
  expect(launchGameSession).toHaveBeenCalledWith(
    'game',
    expect.objectContaining({ width: 2560, height: 1440, platform: 'PC' }),
  )
  expect(localStorage.getItem('streamarr.desktop.game.v1')).toBe(prior)
})

it.each([false, true])(
  'passes an explicitly selected party to a fresh launch (native %s)',
  async (enabled) => {
    native.enabled = enabled
    try {
      const party = { prepare: vi.fn().mockResolvedValue('room'), started: vi.fn() }
      const run = scope.run(() => useGameLaunch({ ...state, party }))
      const result = enabled
        ? { running: true, sessionId: 'game', partyShared: true }
        : { session_id: 'game', party_shared: true }
      if (enabled) native.start.mockResolvedValueOnce(result)
      else launchGameSession.mockResolvedValueOnce(result)
      await run.launchGameStream('ps2')
      if (enabled)
        expect(native.start).toHaveBeenLastCalledWith('game', 'ps2', undefined, undefined, 'room')
      else
        expect(launchGameSession).toHaveBeenLastCalledWith(
          'game',
          expect.objectContaining({ platform: 'ps2', partyId: 'room' }),
        )
      expect(party.started).toHaveBeenCalledWith(result, 'room')
    } finally {
      native.enabled = false
    }
  },
)

it.each([false, true])(
  'a full party is never treated as a download or a second game (native %s)',
  async (enabled) => {
    native.enabled = enabled
    try {
      const attachment = () => ({ session_id: 'existing', mode: 'join', party: 'room' })
      const run = scope.run(() => useGameLaunch({ ...state, attachment }))
      if (enabled) native.start.mockResolvedValueOnce({ errorStatus: 409 })
      else attachGameSession.mockRejectedValueOnce({ response: { status: 409 } })
      await run.launchGameStream()
      expect(state.status.value).toBe('error')
      expect(state.errorMessage.value).toBe('party.gameFull')
      expect(launchGameSession).not.toHaveBeenCalled()
    } finally {
      native.enabled = false
    }
  },
)

it('only offers files and actual game releases, honoring the last ROM choice', async () => {
  const local = { platform: 'n64', downloaded: true, can_launch: true }
  const offer = { platform: 'pc', downloaded: false, release_available: true, can_launch: false }
  getGamePlatforms.mockResolvedValueOnce([local, offer, { platform: 'ds', downloaded: false }])
  expect(await game.fetchGamePlatforms()).toEqual([local, offer])
  const preferred = { ...local, roms: [{ selected: true }] }
  getGamePlatforms.mockResolvedValueOnce([preferred, offer])
  expect(await game.fetchGamePlatforms()).toEqual([preferred])
})
