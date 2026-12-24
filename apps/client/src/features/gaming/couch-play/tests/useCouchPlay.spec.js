import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, reactive, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { usePartyStore } from 'src/features/parties/party'
import { useCouchScreen } from 'src/features/gaming/couch-play/useCouchScreen'
import { useCouchControls } from 'src/features/gaming/couch-play/useCouchControls'
import { screenLayout, screenTiles, assignSeat } from 'src/features/gaming/couch-play/couchLayout'
import { localGamepads, neutral, readGamepad } from 'src/features/gaming/controllers/gamepads'

const api = vi.hoisted(() => ({
  launchGameSession: vi.fn(),
  renewGameTicket: vi.fn(),
  couchScreen: vi.fn(),
  endOwnGame: vi.fn(),
  android: vi.fn(),
  game: vi.fn(),
  pad: vi.fn(),
  suppress: vi.fn(),
}))
vi.mock('src/shared/api/client', () => ({ api: {} }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: { guid: 'self' } }) }))
vi.mock('src/features/gaming/sessions/coordinatorService', () => api)
vi.mock('src/features/gaming/sessions/gameSessions', () => api)
vi.mock('src/platform/android/game', () => ({
  setAndroidGameMode: api.game,
  listenAndroidPad: api.pad,
}))
vi.mock('src/platform/runtime', () => ({ isAndroidApp: api.android }))
vi.mock('src/shared/navigation/useCouchMode', () => ({
  useCouchMode: () => ({ setSuppressed: api.suppress }),
}))
vi.mock('src/features/gaming/streaming/useCoordinatorStreaming', () => ({
  useCoordinatorStreaming: vi.fn(),
}))

const game = { mediaId: 'one', title: 'Title', kind: 'host' }
const guest = { ...game, kind: 'guest' }
const account = { mediaId: 'two', title: 'Another', kind: 'account' }

beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers()
  setActivePinia(createPinia())
  api.android.mockReturnValue(false)
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('Couch Play selection', () => {
  it('only a one-time local decision can request multiple pads or multiple games', () => {
    const s = usePartyStore()
    expect(s.planGame('one', { pads: 5 })).toBeNull()
    const same = s.planGame('one', { pads: 3 })
    expect(s.takeGameLaunch('forged', 'one')).toBeNull()
    expect(s.takeGameLaunch(same.query.lobby, 'another')).toBeNull()
    expect(s.takeGameLaunch(same.query.lobby, 'one')).toMatchObject({ room: null, pads: 3 })
    expect(s.takeGameLaunch(same.query.lobby, 'one')).toBeNull()
    const split = s.planScreens([game, guest, account], 'grid')
    expect(s.takeScreens('forged')).toBeNull()
    expect(s.takeScreens(split.query.lobby)).toEqual({
      screens: [game, guest, account],
      layout: 'grid',
    })
    expect(s.takeScreens(split.query.lobby)).toBeNull()
  })
  it('does not start two hosts, five seats, a stale plan, or a wall inside an online party', () => {
    const s = usePartyStore()
    for (const seats of [[game], [game, game], [guest, game], [game, guest, guest, guest, guest]])
      expect(s.planScreens(seats)).toBeNull()
    const plan = s.planScreens([game, account])
    vi.advanceTimersByTime(61000)
    expect(s.takeScreens(plan.query.lobby)).toBeNull()
    s.activeParty = { guid: 'online' }
    expect(s.planScreens([game, guest])).toBeNull()
  })
  it('fits a shared screen in landscape, portrait, and a centered three-player grid', () => {
    expect(screenLayout(2, 'auto', 1600, 800)).toEqual([
      [0, 0, 0.5, 1],
      [0.5, 0, 0.5, 1],
    ])
    expect(screenLayout(2, 'auto', 800, 1600)).toEqual([
      [0, 0, 1, 0.5],
      [0, 0.5, 1, 0.5],
    ])
    expect(screenLayout(3, 'auto', 1600, 800)[2]).toEqual([0.25, 0.5, 0.5, 0.5])
    expect(screenLayout(4, 'vertical', 1600, 800)[3]).toEqual([0, 0.75, 1, 0.25])
    expect(screenLayout(4, 'grid', 1600, 800)[3]).toEqual([0.5, 0.5, 0.5, 0.5])
  })
  it('tiles two plus two by output and respects each monitor orientation', () => {
    const portrait = [{ id: 'aux', width: 1080, height: 1920 }]
    const side = screenLayout(2, 'horizontal', 1600, 900)
    const stacked = screenLayout(2, 'vertical', 1080, 1920)
    expect(screenTiles([null, null, 'aux', 'aux'], 'auto', 1600, 900, portrait)).toEqual([
      ...side,
      ...stacked,
    ])
    expect(screenTiles([null, 'aux', null, 'aux'], 'horizontal', 1600, 900, portrait)).toEqual([
      side[0],
      side[0],
      side[1],
      side[1],
    ])
    expect(screenTiles([null, 'aux', 'aux', 'aux'], 'auto', 1600, 900, portrait)).toEqual([
      [0, 0, 1, 1],
      ...screenLayout(3, 'grid', 1080, 1920),
    ])
    expect(screenTiles([null, 'aux', 'third', 'fourth'], 'auto', 1600, 900, portrait)).toEqual(
      Array(4).fill([0, 0, 1, 1]),
    )
  })
  it('returns an unplugged output to the same seat without leaving a gap', () => {
    const full = [0, 0, 1, 1]
    expect(screenTiles([null, 'monitor'], 'grid', 1600, 900)).toEqual([full, full])
    expect(screenTiles([null, 'monitor', null], 'horizontal', 1600, 900)).toEqual([
      [0, 0, 0.5, 1],
      full,
      [0.5, 0, 0.5, 1],
    ])
    expect(screenTiles([null, null], 'horizontal', 1600, 900)).toEqual(
      screenLayout(2, 'horizontal', 1600, 900),
    )
  })
})

describe('Independent seats', () => {
  it('starts fresh profiles, reattaches on retry, and only ends our own session', async () => {
    api.launchGameSession.mockResolvedValue({ session_id: 'one-session' })
    api.endOwnGame.mockResolvedValue({})
    const native = vi.fn().mockResolvedValue(null)
    const s = useCouchScreen(guest, 1, native)
    await s.start()
    await s.start()
    expect(api.launchGameSession).toHaveBeenCalledExactlyOnceWith(
      'one',
      expect.objectContaining({ couch: 'guest' }),
    )
    expect(native).toHaveBeenCalledWith({
      action: 'attach',
      player: 1,
      session: 'one-session',
      media: 'one',
    })
    await s.close()
    await s.close()
    expect(api.endOwnGame).toHaveBeenCalledExactlyOnceWith('one-session')
  })
  it('closes a newly allocated guest even if the user left before launch completed', async () => {
    const pending = Promise.withResolvers()
    api.launchGameSession.mockReturnValue(pending.promise)
    api.endOwnGame.mockResolvedValue({})
    const native = vi.fn()
    const s = useCouchScreen(guest, 1, native)
    const opening = s.start()
    await s.close()
    pending.resolve({ session_id: 'late' })
    await opening
    expect(api.endOwnGame).toHaveBeenCalledExactlyOnceWith('late')
    expect(native).not.toHaveBeenCalled()
  })
  it('uses explicit approval and a pad-only ticket on the shared display', async () => {
    const claim = { room: 'room', code: 'ZXCV2345' }
    api.couchScreen
      .mockResolvedValueOnce(claim)
      .mockResolvedValueOnce({ status: 'pending' })
      .mockResolvedValueOnce({ status: 'ready' })
      .mockResolvedValue({ status: 'connected' })
    const native = vi.fn().mockResolvedValue(null)
    const s = useCouchScreen(account, 2, native)
    await s.start()
    expect(api.couchScreen).toHaveBeenCalledWith('create', { media_id: 'two', slot: 3 })
    await vi.advanceTimersByTimeAsync(1200)
    expect(native).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1600)
    expect(native).toHaveBeenCalledWith({ action: 'attach', player: 2, pair: claim })
    await vi.advanceTimersByTimeAsync(9000)
    expect(api.couchScreen).toHaveBeenCalledWith('display', { ...claim, action: 'heartbeat' })
    await s.close()
    expect(api.couchScreen).toHaveBeenLastCalledWith('display', { ...claim, action: 'close' })
    expect(api.endOwnGame).not.toHaveBeenCalled()
    expect(api.launchGameSession).not.toHaveBeenCalled()
    expect(vi.getTimerCount()).toBe(0)
  })
  it('removes the picture if the owner revokes the pairing', async () => {
    api.couchScreen
      .mockResolvedValueOnce({ room: 'x', code: 'ZXCV2345' })
      .mockResolvedValueOnce({ status: 'ready' })
      .mockRejectedValue({ response: { status: 404 } })
    const native = vi.fn().mockResolvedValue(null)
    const s = useCouchScreen(account, 1, native)
    await s.start()
    await vi.advanceTimersByTimeAsync(10500)
    expect(s.phase.value).toBe('expired')
    expect(s.code.value).toBe('')
    expect(native).toHaveBeenLastCalledWith({ action: 'detach', player: 1 })
    await s.close()
    expect(api.endOwnGame).not.toHaveBeenCalled()
  })
})

describe('Couch controllers', () => {
  it('keeps a unique seat per physical device', () => {
    expect(assignSeat([2, 0, 1], 0, 0)).toEqual([0, 2, 1])
    expect(assignSeat([0, 1], 9, 1)).toEqual([0, 1])
  })
  it('preserves P2 when P1 unplugs and neutralizes all held input on blur', () => {
    const calls = vi.fn()
    let paint
    vi.stubGlobal('requestAnimationFrame', (fn) => {
      paint = fn
      return 5
    })
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
    const make = (index) => ({
      id: 'Gamepad',
      index,
      connected: true,
      mapping: 'standard',
      axes: [0, 0, 0, 0],
      buttons: [{ pressed: true }],
    })
    let pads = [make(5), make(9)]
    vi.stubGlobal('navigator', { getGamepads: () => pads })
    const stop = localGamepads({ count: 2, onPad: calls })
    paint()
    calls.mockClear()
    pads = pads.slice(1)
    paint()
    expect(calls).toHaveBeenCalledWith(0, null)
    expect(calls).toHaveBeenCalledWith(1, readGamepad(pads[0]), pads[0])
    window.dispatchEvent(new Event('blur'))
    expect(calls).toHaveBeenCalledWith(1, null)
    stop()
  })
  it('moves a pair atomically, rejects a failed reassignment and returns both on unplug without reattaching', async () => {
    const scope = effectScope()
    const screens = [0, 1, 2, 3].map((index) =>
      reactive({ index, phase: 'playing', volume: 85, pad: vi.fn() }),
    )
    const monitors = ref([null, null, null, null])
    let actual = monitors.value.slice()
    const native = vi.fn(async (msg) => {
      if (msg.action === 'outputs')
        return [{ id: 'aux', label: 'Monitor', width: 900, height: 1600 }]
      if (msg.action === 'monitors') {
        if (msg.monitors.includes('missing')) throw Error('unavailable')
        actual = msg.monitors
        return actual
      }
      if (msg.action === 'update')
        return {
          connected: Array(4).fill(true),
          phases: Array(4).fill('playing'),
          monitors: actual,
        }
    })
    const tiles = (targets, available) => screenTiles(targets, 'auto', 1600, 900, available)
    const controls = scope.run(() => useCouchControls(screens, tiles, native, vi.fn(), monitors))
    await controls.start()
    await controls.move(['aux', null, null, null])
    expect(actual[0]).toBeNull()
    const paired = [null, null, 'aux', 'aux']
    await controls.move(paired)
    expect(native).toHaveBeenLastCalledWith({
      action: 'monitors',
      monitors: paired,
      rects: [
        ...screenLayout(2, 'horizontal', 1600, 900),
        ...screenLayout(2, 'vertical', 900, 1600),
      ],
    })
    expect(controls.rects.value[2]).toEqual([0, 0, 1, 0.5])
    await expect(controls.move([null, null, 'aux', 'missing'])).rejects.toThrow('unavailable')
    expect(monitors.value).toEqual(paired)
    await vi.advanceTimersByTimeAsync(400)
    expect(controls.rects.value[0]).toEqual([0, 0, 0.5, 1])
    actual = [null, null, null, null]
    await vi.advanceTimersByTimeAsync(400)
    expect(controls.rects.value).toEqual(screenLayout(4, 'grid', 1600, 900))
    expect(controls.routing.value).toEqual([0, 1, 2, 3])
    expect(native.mock.calls.some(([msg]) => msg.action === 'attach')).toBe(false)
    await controls.stop()
    expect(native).toHaveBeenLastCalledWith({ action: 'close' })
    expect(document.body.classList.contains('streamarr-native-video')).toBe(false)
    expect(vi.getTimerCount()).toBe(0)
    scope.stop()
  })
  it('routes a newly connected gamepad on its first press and consumes the assignment', async () => {
    vi.stubGlobal('RTCPeerConnection', class {})
    vi.stubGlobal('requestAnimationFrame', () => 1)
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
    const screens = [0, 1].map((index) => ({ index, pad: vi.fn() }))
    const controls = useCouchControls(screens, () => [], null, vi.fn(), ref([]))
    await controls.start()
    try {
      controls.select(1)
      const pad = {
        index: 5,
        id: 'USB',
        connected: true,
        mapping: 'standard',
        axes: [],
        buttons: [{ pressed: true }],
      }
      const change = () =>
        window.dispatchEvent(Object.assign(new Event('gamepadconnected'), { gamepad: pad }))
      change()
      expect(controls.routing.value).toEqual([1, 0])
      expect(screens[1].pad).toHaveBeenLastCalledWith(null)
      pad.buttons[0].pressed = false
      change()
      pad.buttons[0].pressed = true
      change()
      expect(screens[1].pad).toHaveBeenLastCalledWith(readGamepad(pad))
    } finally {
      await controls.stop()
    }
  })
  it('routes native Android pads and consumes the button used to change seats', async () => {
    api.android.mockReturnValue(true)
    api.game.mockResolvedValue()
    vi.stubGlobal('RTCPeerConnection', class {})
    vi.stubGlobal('requestAnimationFrame', () => 1)
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
    const screens = [0, 1].map((index) => ({ index, pad: vi.fn() }))
    const controls = useCouchControls(screens, () => [], null, vi.fn(), ref([]))
    await controls.start()
    expect(api.game).toHaveBeenCalledWith(true, 2)
    const listener = api.pad.mock.calls[0][0]
    const press = { ...neutral, player: 1, buttons: [true] }
    controls.select(0)
    listener({ ...neutral, player: 1 })
    listener(press)
    expect(controls.routing.value).toEqual([1, 0])
    expect(screens[0].pad).not.toHaveBeenCalledWith(press)
    listener({ ...neutral, player: 1 })
    listener(press)
    expect(screens[0].pad).toHaveBeenLastCalledWith(press)
    await controls.stop()
    expect(api.game).toHaveBeenLastCalledWith(false)
  })
})
