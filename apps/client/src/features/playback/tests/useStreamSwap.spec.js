import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ref, shallowRef } from 'vue'
import { seekPlayback, releaseStreamSession } from '../usePlay'
import { useStreamSwap } from '../useStreamSwap'

vi.mock('../usePlay', () => ({
  seekPlayback: vi.fn(),
  releaseStreamSession: vi.fn(),
  getPlaylistUrl: (id) => `/fixture/${id}/playlist.m3u8`,
}))

function mountStream() {
  const player = {
    pause: vi.fn(),
    src: vi.fn(),
    play: vi.fn(async () => {}),
    error: vi.fn(),
    tech: vi.fn(),
    buffered: () => ({ length: 1, start: () => 3, end: () => 12 }),
  }
  const state = {
    videoJsPlayer: shallowRef(player),
    sessionId: ref('first'),
    playToken: ref('initial'),
    streamInfo: ref({}),
    playbackMethod: ref('transcode'),
    directStreamUrl: ref(''),
    transcodeStartPosition: ref(44),
    streamPosition: ref(5),
    currentMediaSourceId: ref('file'),
    currentAudioStreamIndex: ref(7),
    playbackTargetOptions: ref({}),
    isSeeking: ref(false),
  }
  const readiness = {
    waitForHlsStreamReady: vi.fn(async () => true),
    cancelStreamReadiness: vi.fn(),
  }
  const onSwapError = vi.fn()
  let swap
  const wrapper = mount({
    setup() {
      swap = useStreamSwap({ state, uuid: ref('video'), readiness, onSwapError })
      return () => null
    },
  })
  return { state, player, wrapper, readiness, onSwapError, ...swap }
}
function response(id) {
  return { session_id: id, token: 'token-' + id, audio_track: 3, playback_method: 'transcode' }
}
beforeEach(() => {
  vi.useFakeTimers()
  vi.resetAllMocks()
  releaseStreamSession.mockResolvedValue({})
})
afterEach(() => vi.useRealTimers())

it('releases a session that was allocated after the player closed without stopping the current one', async () => {
  const { state, player, wrapper, readiness, swapStreamSource } = mountStream()
  const pending = Promise.withResolvers()
  seekPlayback.mockReturnValueOnce(pending.promise)
  const result = swapStreamSource({ position: 80 })
  wrapper.unmount()
  pending.resolve(response('late'))
  expect(await result).toBe(false)
  expect(state.isSeeking.value).toBe(false)
  expect(player.pause).not.toHaveBeenCalled()
  expect(readiness.waitForHlsStreamReady).not.toHaveBeenCalled()
  expect(releaseStreamSession).toHaveBeenCalledExactlyOnceWith('late', 'token-late')
})

it('only swaps the last requested source and disposes delayed authentication callbacks', async () => {
  const { state, player, wrapper, readiness, onSwapError, swapStreamSource, isPositionBuffered } =
    mountStream()
  expect(isPositionBuffered(13)).toBe(true)
  expect(isPositionBuffered(45)).toBe(false)
  const pending = Promise.withResolvers()
  readiness.waitForHlsStreamReady.mockReturnValueOnce(pending.promise)
  seekPlayback.mockResolvedValueOnce(response('older')).mockResolvedValueOnce(response('latest'))
  const older = swapStreamSource({ position: 80 })
  await flushPromises()
  const latest = swapStreamSource({ position: 100, persistAudioTrack: false })
  expect(await latest).toBe(true)
  pending.resolve(false)
  expect(await older).toBe(false)
  expect(onSwapError).not.toHaveBeenCalled()
  expect(state.sessionId.value).toBe('latest')
  expect(state.transcodeStartPosition.value).toBe(100)
  expect(state.currentAudioStreamIndex.value).toBe(7)
  expect(player.src).toHaveBeenCalledExactlyOnceWith({
    src: '/fixture/latest/playlist.m3u8',
    type: 'application/x-mpegURL',
  })
  expect(releaseStreamSession).toHaveBeenCalledExactlyOnceWith('older', 'token-older')
  wrapper.unmount()
  player.tech.mockClear()
  await vi.runAllTimersAsync()
  expect(player.tech).not.toHaveBeenCalled()
})

it.each(['timeout', 'denied'])(
  'reports %s once and discards only the unused transcode',
  async (failure) => {
    const { state, wrapper, readiness, onSwapError, swapStreamSource } = mountStream()
    if (failure === 'denied')
      readiness.waitForHlsStreamReady.mockRejectedValueOnce({ httpStatus: 403 })
    else readiness.waitForHlsStreamReady.mockResolvedValueOnce(false)
    seekPlayback.mockResolvedValueOnce(response('rejected'))
    expect(await swapStreamSource({ position: 8, label: 'track' })).toBe(false)
    expect(state.sessionId.value).toBe('first')
    expect(onSwapError).toHaveBeenCalledExactlyOnceWith('track')
    expect(releaseStreamSession).toHaveBeenCalledExactlyOnceWith('rejected', 'token-rejected')
    wrapper.unmount()
  },
)
