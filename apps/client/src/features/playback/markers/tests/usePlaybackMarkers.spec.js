import { effectScope, ref, nextTick } from 'vue'
import { it, expect, vi } from 'vitest'
import { usePlaybackMarkers } from 'src/features/playback/markers/usePlaybackMarkers'
import { playerMarkers } from 'src/features/playback/markers/markerApi'

vi.mock('src/features/playback/markers/markerApi', () => ({ playerMarkers: vi.fn() }))

it('resumes when online, aborts old episodes and stops polling after both markers arrive', async () => {
  vi.useFakeTimers()
  const scope = effectScope()
  const offline = ref(true)
  const uuid = ref('old')
  const markers = ref(null)
  const complete = [
    { marker_type: 'intro', start: 0, end: 60 },
    { marker_type: 'outro', start: 2000, end: 2100 },
  ]
  let finish
  playerMarkers
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    .mockResolvedValue(complete)
  try {
    scope.run(() =>
      usePlaybackMarkers({
        playingDownload: ref(true),
        status: ref('native-streaming'),
        contentType: ref('episode'),
        uuid,
        markers,
        unavailable: () => offline.value,
        localOnly: () => false,
      }),
    )
    await vi.advanceTimersByTimeAsync(10000)
    expect(playerMarkers).not.toHaveBeenCalled()
    offline.value = false
    await nextTick()
    await vi.advanceTimersByTimeAsync(1)
    const [, signal, analyze] = playerMarkers.mock.calls[0]
    expect(analyze).toBe(true)
    uuid.value = 'new'
    await nextTick()
    expect(signal.aborted).toBe(true)
    await vi.advanceTimersByTimeAsync(1)
    finish([{ marker_type: 'intro', start: 90, end: 120 }])
    await vi.advanceTimersByTimeAsync(30000)
    expect(playerMarkers).toHaveBeenCalledTimes(2)
    expect(markers.value).toEqual(complete)
  } finally {
    scope.stop()
    vi.useRealTimers()
  }
})
