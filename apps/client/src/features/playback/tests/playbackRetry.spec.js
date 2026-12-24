import { effectScope, ref } from 'vue'
import { expect, it, vi } from 'vitest'
import {
  transportFailure,
  usePlaybackRetry,
  playbackRetryDelays,
} from 'src/features/playback/usePlaybackRetry'

it('retries network failures but respects permissions and codec errors', () => {
  for (const error of [
    { errorCode: 2001 },
    { errorCode: 2002 },
    { code: 2 },
    { response: { status: 503 } },
  ])
    expect(transportFailure(error)).toBe(true)
  for (const error of [
    { errorCode: 4001 },
    { httpStatus: 403, errorCode: 2001 },
    { code: 3 },
    { response: { status: 401 } },
  ])
    expect(transportFailure(error)).toBe(false)
})

it('bounds retries and cancels them on item changes or disposal', async () => {
  vi.useFakeTimers()
  const scope = effectScope()
  const guid = ref('a')
  const retry = scope.run(() => usePlaybackRetry(guid))
  const restart = vi.fn()
  try {
    for (const delay of playbackRetryDelays) {
      expect(retry.schedule(restart)).toBe(true)
      retry.schedule(restart)
      await vi.advanceTimersByTimeAsync(delay)
    }
    expect(retry.schedule(restart)).toBe(false)
    expect(restart).toHaveBeenCalledTimes(playbackRetryDelays.length)
    guid.value = 'b'
    expect(retry.schedule(restart)).toBe(true)
    guid.value = 'a'
    await vi.advanceTimersByTimeAsync(2000)
    retry.schedule(restart)
    scope.stop()
    await vi.advanceTimersByTimeAsync(2000)
    expect(restart).toHaveBeenCalledTimes(playbackRetryDelays.length)
  } finally {
    scope.stop()
    vi.useRealTimers()
  }
})
