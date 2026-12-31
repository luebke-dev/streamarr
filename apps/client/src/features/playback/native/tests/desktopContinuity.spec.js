import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest'
import { effectScope, ref, nextTick } from 'vue'
import {
  preloadWindow,
  useDesktopContinuity,
} from 'src/features/playback/native/useDesktopContinuity'
import {
  receivePlayback,
  confirmPlayback,
  sendPlayback,
} from 'src/features/remote-control/mediaHandoff'
const mocks = vi.hoisted(() => ({
  preload: vi.fn(),
  cancelPreload: vi.fn(),
  get: vi.fn(),
  post: vi.fn(),
}))
vi.mock('src/platform/nativePlayer', () => ({ getNativePlayer: () => mocks }))
vi.mock('src/shared/api/client', () => ({ api: mocks }))
let scope
beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  scope = effectScope()
})
afterEach(() => {
  scope.stop()
  vi.useRealTimers()
})
function playback(recoveryHeight) {
  const advance = vi.fn()
  const next = vi.fn(() => 'b')
  const state = ref({ itemGuid: 'a', active: false, duration: 1500, position: 0, loaded: true })
  const player = { state, summary: ref(null), restartAt: vi.fn() }
  const release = vi.fn(),
    fail = vi.fn()
  const result = scope.run(() =>
    useDesktopContinuity({
      recoveryHeight,
      guid: ref('a'),
      markers: ref([{ marker_type: 'credits', start: 1350 }]),
      next,
      advance,
      enabled: () => true,
      player,
      release,
      fail,
    }),
  )
  mocks.preload.mockResolvedValue({ session_id: 12, play_token: 'session' })
  mocks.cancelPreload.mockResolvedValue(true)
  state.value.active = true
  return { ...result, player, state: state.value, release, fail, advance, next }
}
describe('desktop episode continuity', () => {
  it('starts before each potentially skippable marker and falls back to the end', () => {
    const m = [
      { marker_type: 'outro', start: 1000 },
      { marker_type: 'credits', start: 1200 },
    ]
    expect(preloadWindow(1500, 974, m)).toBe(false)
    expect(preloadWindow(1500, 975, m)).toBe(true)
    expect(preloadWindow(1500, 1175, m)).toBe(true)
    expect(preloadWindow(1500, 1150, m, 2)).toBe(true)
    expect(preloadWindow(1500, 1475, null)).toBe(true)
    expect(preloadWindow(1500, 1500, m)).toBe(false)
  })
  it('prepares synchronously on a seek to credits, once only', async () => {
    const p = playback()
    p.state.position = 1350
    p.prepare(true)
    expect(mocks.preload).toHaveBeenCalledTimes(1)
    await p.ready('b')
    p.discard()
    await vi.advanceTimersByTimeAsync(1)
    expect(p.release).toHaveBeenCalledWith(12, 'session')
  })
  it('never releases a consumed session', async () => {
    const p = playback()
    p.state.position = 1325
    mocks.cancelPreload.mockResolvedValue(false)
    p.player.summary.value = { item_guid: 'b' }
    await vi.advanceTimersByTimeAsync(1)
    expect(p.release).not.toHaveBeenCalled()
  })
  it('does not reconnect a paused film or a normal end', async () => {
    const p = playback()
    p.state.paused = true
    await nextTick()
    await vi.advanceTimersByTimeAsync(42000)
    p.state.paused = false
    p.state.ended = true
    await vi.advanceTimersByTimeAsync(42000)
    expect(p.player.restartAt).not.toHaveBeenCalled()
  })
  it('consumes a prepared next episode when the final segment fails near the end', async () => {
    const p = playback()
    p.state.position = 1476
    await p.ready('b')
    p.state.position = 1496.9
    Object.assign(p.state, { error: 'network', active: false, loaded: false })
    expect(p.recover()).toBe(true)
    await vi.advanceTimersByTimeAsync(5000)
    expect(p.advance).toHaveBeenCalledOnce()
    expect(mocks.cancelPreload).not.toHaveBeenCalled()
    expect(p.player.restartAt).not.toHaveBeenCalled()
  })
  it.each(['unavailable', 'changed', 'cancelled', 'paused', 'early', 'seek', 'expired'])(
    'does not skip to the next episode on a %s recovery',
    async (kind) => {
      const p = playback()
      if (kind === 'unavailable') mocks.preload.mockRejectedValueOnce(new Error('missing'))
      p.state.position = kind === 'seek' ? 1498 : 1476
      await p.ready('b')
      p.state.position = kind === 'early' ? 1494 : 1498
      if (kind === 'changed') p.next.mockReturnValue('c')
      if (kind === 'cancelled') p.next.mockReturnValue(false)
      if (kind === 'expired') vi.setSystemTime(Date.now() + 91_000)
      Object.assign(p.state, {
        paused: kind === 'paused',
        error: 'network',
        active: false,
        loaded: false,
      })
      expect(p.recover()).toBe(true)
      await vi.advanceTimersByTimeAsync(1100)
      expect(p.advance).not.toHaveBeenCalled()
      expect(p.player.restartAt).toHaveBeenCalledWith(p.state.position)
    },
  )
  it('resumes the interrupted episode after the server returns without completing it', async () => {
    const p = playback()
    Object.assign(p.state, {
      position: 356.5,
      duration: 3026,
      error: 'network',
      active: false,
      loaded: false,
    })
    p.player.restartAt
      .mockImplementationOnce(async () => {
        p.state.position = 0
        throw Error('server unavailable')
      })
      .mockImplementationOnce(async (target) => {
        Object.assign(p.state, { active: true, loaded: true, position: target, error: null })
      })
    expect(p.recover()).toBe(true)
    p.recover()
    await vi.advanceTimersByTimeAsync(3100)
    expect(p.player.restartAt.mock.calls).toEqual([[356.5], [356.5]])
    expect(p.state.ended).toBeFalsy()
    expect(p.fail).not.toHaveBeenCalled()
  })

  it('cancels a pending reconnect on leaving the player', async () => {
    const p = playback()
    p.recover()
    scope.stop()
    await vi.advanceTimersByTimeAsync(5000)
    expect(p.player.restartAt).not.toHaveBeenCalled()
  })

  it('recovers a stall from the current position and caps failed attempts', async () => {
    const p = playback()
    p.state.position = 456
    await nextTick()
    p.player.restartAt.mockImplementation(async () => {
      p.state.error = 'network'
      throw Error('network')
    })
    await vi.advanceTimersByTimeAsync(60000)
    expect(p.player.restartAt).toHaveBeenCalledWith(456)
    expect(p.player.restartAt).toHaveBeenCalledTimes(6)
    expect(p.fail).toHaveBeenCalledTimes(1)
  })
})
describe('handoff', () => {
  const device = { device_id: 'my-phone' }
  const playing = (guid) => ({
    data: {
      now_playing: {
        media_guid: guid,
        media_type: 'episode',
        position_seconds: 65,
        is_playing: true,
      },
    },
  })
  it('keeps both players intact if the requested source has changed or paused', async () => {
    const push = vi.fn()
    const paused = playing('a')
    paused.data.now_playing.is_playing = false
    mocks.get.mockResolvedValueOnce(playing('b')).mockResolvedValueOnce(paused)
    expect(await receivePlayback(device, { push }, 'a')).toBe(false)
    expect(await receivePlayback(device, { push }, 'a')).toBe(false)
    expect(push).not.toHaveBeenCalled()
    expect(mocks.post).not.toHaveBeenCalled()
  })

  it('keeps queue options and the exact repeated track during music handoff', async () => {
    const remote = { sendPlayCommand: vi.fn().mockResolvedValue(true) }
    const ids = ['a', 'b', 'a']
    const music = { order: [2, 0, 1], repeat: 'all', radio_seed: 'artist', local_only: true }
    const queue = { ids, index: 2, ...music }
    const after = playing('a')
    after.data.now_playing.position_seconds++
    mocks.get.mockResolvedValueOnce(playing('b')).mockResolvedValueOnce(after)
    const result = sendPlayback(remote, device, 'a', 65, new AbortController().signal, queue)
    await vi.advanceTimersByTimeAsync(750)
    expect(await result).toBe(true)
    expect(remote.sendPlayCommand).toHaveBeenCalledExactlyOnceWith(
      ids,
      { mediaType: 'audio', startIndex: 2, startPositionSeconds: 65, music },
      device,
    )
  })

  it('transfers the live chapter and never pauses a chapter that has changed', async () => {
    const book = (id) => {
      const state = playing('book')
      Object.assign(state.data.now_playing, { media_type: 'audiobook', media_source_id: id })
      return state
    }
    const push = vi.fn()
    mocks.get.mockResolvedValue(book('two'))
    await receivePlayback(device, { push }, 'book')
    expect(push).toHaveBeenCalledWith({
      path: '/play/book',
      query: { type: 'book', t: '65', media_source_id: 'two' },
    })
    await confirmPlayback('book', 66, 'one')
    expect(mocks.post).not.toHaveBeenCalled()
    await confirmPlayback('book', 66, 'two')
    expect(mocks.post).toHaveBeenCalledOnce()
    await receivePlayback(device, { push }, 'book')
    mocks.get.mockResolvedValue(book('three'))
    await confirmPlayback('book', 66, 'two')
    expect(mocks.post).toHaveBeenCalledOnce()
  })
  it('pauses only after a confirmed start and checks the source again', async () => {
    mocks.get.mockResolvedValue(playing('a'))
    const push = vi.fn()
    await receivePlayback(device, { push })
    expect(push).toHaveBeenCalledWith({ path: '/play/a', query: { type: 'episode', t: '65' } })
    expect(mocks.post).not.toHaveBeenCalled()
    await confirmPlayback('a', 0)
    await confirmPlayback('a', 65)
    expect(mocks.post).not.toHaveBeenCalled()
    await confirmPlayback('a', 66)
    expect(mocks.post).toHaveBeenCalledTimes(1)
    await receivePlayback(device, { push })
    mocks.get.mockResolvedValue(playing('b'))
    await confirmPlayback('a', 66)
    expect(mocks.post).toHaveBeenCalledTimes(1)
  })
  it('does not accept an unrelated stream as confirmation', async () => {
    const remote = { setTargetDevice: vi.fn(), sendPlayCommand: vi.fn().mockResolvedValue(true) }
    mocks.get.mockResolvedValue(playing('b'))
    const result = sendPlayback(remote, device, 'a', 65.5, new AbortController().signal)
    await vi.advanceTimersByTimeAsync(16000)
    expect(await result).toBe(false)
    expect(remote.setTargetDevice).not.toHaveBeenCalled()
    expect(remote.sendPlayCommand).toHaveBeenCalledWith(['a'], { startPositionSeconds: 65 }, device)
  })
})

describe('handoff recovery', () => {
  const device = { device_id: 'tv' }
  const status = (position) => ({
    data: {
      now_playing: {
        media_type: 'movie',
        media_guid: 'film',
        position_seconds: position,
        is_playing: true,
      },
    },
  })
  it('rechecks after a failed source read without pausing early', async () => {
    mocks.get
      .mockResolvedValueOnce(status(20))
      .mockRejectedValueOnce(Error('offline'))
      .mockResolvedValueOnce(status(22))
    await receivePlayback(device, { push: vi.fn() })
    await confirmPlayback('film', 21)
    expect(mocks.post).not.toHaveBeenCalled()
    await confirmPlayback('film', 22)
    expect(mocks.post).toHaveBeenCalledTimes(1)
  })
  it('accepts a delayed progress report after transient errors', async () => {
    mocks.get.mockResolvedValueOnce({ data: {} })
    for (let i = 0; i < 8; i++) mocks.get.mockRejectedValueOnce(Error('offline'))
    mocks.get.mockResolvedValueOnce(status(27))
    const remote = { setTargetDevice: vi.fn(), sendPlayCommand: vi.fn().mockResolvedValue(true) }
    const result = sendPlayback(remote, device, 'film', 20, new AbortController().signal)
    await vi.advanceTimersByTimeAsync(8000)
    expect(await result).toBe(true)
  })
})

it('reduces quality only on a stalled empty buffer', async () => {
  const reduce = vi.fn(() => 720)
  const p = playback(reduce)
  p.state.position = 120
  p.state.bufferedSeconds = 0
  await nextTick()
  await vi.advanceTimersByTimeAsync(18500)
  expect(reduce).toHaveBeenCalledOnce()
  expect(p.player.restartAt).toHaveBeenCalledWith(120, 720)
})
