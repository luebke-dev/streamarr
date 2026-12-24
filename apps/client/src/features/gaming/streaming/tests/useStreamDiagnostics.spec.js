import { afterEach, expect, it, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import { useStreamDiagnostics } from '../useStreamDiagnostics'

let scope
afterEach(() => {
  scope.stop()
  vi.restoreAllMocks()
})

function diagnostics(device) {
  scope = effectScope()
  const interrupted = ref(false)
  const desktop = ref(device)
  const stream = { streaming: ref(true), stats: ref({}) }
  const clock = vi.spyOn(performance, 'now').mockReturnValue(0)
  const view = scope.run(() =>
    useStreamDiagnostics({
      stream,
      interrupted,
      desktopState: () => desktop.value,
      fallbackCodec: 'AV1',
    }),
  )
  return { view, interrupted, desktop, stream, clock }
}

it('reports actual presentation stats and skips disconnected intervals in computed averages', async () => {
  const { desktop, interrupted, clock, view, stream } = diagnostics({ width: 2560, height: 1440 })
  expect(view.summary()).toBeUndefined()
  stream.stats.value = { loss: 0.1, targetFps: 60 }
  const report = { frames: 1, fps: 60, render_fps: 58, mbps: 8, rtt_ms: 0.4, video_codec: 'h265' }
  desktop.value.stats = report
  await nextTick()
  expect(view.stats.value).toMatchObject({
    fps: 58,
    decodedFps: 60,
    resolution: '2560×1440',
    codec: 'HEVC',
    loss: 0.1,
  })
  expect(view.ping.value).toBe('<1')
  clock.mockReturnValue(1000)
  desktop.value.stats = { ...report }
  await nextTick()
  interrupted.value = true
  await nextTick()
  expect(view.ping.value).toBeNull()
  expect(view.latencyStages.value.every((row) => row.value === null)).toBe(true)
  clock.mockReturnValue(3000)
  interrupted.value = false
  await nextTick()
  clock.mockReturnValue(4000)
  desktop.value.stats = { ...report, render_fps: 50 }
  await nextTick()
  expect(view.summary()).toMatchObject({ fps: 54, bytes: 2000000 })
})

it('uses WebRTC counters and limits the history even when the overlay stays hidden', async () => {
  const { view, stream, clock } = diagnostics()
  for (let n = 1; n <= 60; n++) {
    clock.mockReturnValue(n * 1000)
    stream.stats.value = { frames: n, fps: 30, averageFps: 28, receivedBytes: n * 128 }
    await nextTick()
  }
  expect(view.summary()).toMatchObject({ bytes: 7680, fps: 28 })
  expect(view.charts.value).toHaveLength(4)
  for (const row of view.charts.value) expect(row.points.split(' ')).toHaveLength(30)
})
