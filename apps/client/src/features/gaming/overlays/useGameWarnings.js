import { computed, ref, watch, onScopeDispose } from 'vue'
import { gameGpuPercent } from 'src/features/gaming/sessions/coordinatorService'
import { createGameWarning, gameNotices } from 'src/features/gaming/sessions/gamePreferences'

export function useGameWarnings({
  sessionId,
  stats,
  streaming,
  interrupted,
  showDebug,
  warningsEnabled,
  controllerConnected,
  effective,
  desktop,
}) {
  const problem = ref(null)
  const notice = ref(null)
  const gpuPercent = ref(null)
  const sampleWarning = createGameWarning()
  const warning = computed(() => {
    if (!warningsEnabled.value) return null
    if (problem.value?.key === 'streamStalled') return problem.value
    if (notice.value?.key === 'streamReduced' && problem.value?.key === 'streamLoss')
      return { ...notice.value, key: 'streamLossReduced' }
    if (notice.value) return notice.value
    if (problem.value?.key === 'streamFps' && gpuPercent.value >= 95)
      return { key: 'streamGpu', icon: 'mdi-expansion-card', value: gpuPercent.value }
    return problem.value
  })

  // Only request server stats during sustained frame drops or when diagnostics
  // are open. Old servers and unsupported GPUs keep the generic FPS warning.
  watch(
    () =>
      streaming.value &&
      !interrupted.value &&
      (showDebug.value || problem.value?.key === 'streamFps') &&
      sessionId(),
    (id, _, cleanup) => {
      gpuPercent.value = null
      if (!id) return
      let stopped = false
      let timer
      async function readGpu() {
        let value = null
        try {
          value = await gameGpuPercent(id)
        } catch {
          // Optional telemetry must never disrupt playback.
        }
        if (stopped) return
        gpuPercent.value = value
        timer = setTimeout(readGpu, 5000)
      }
      void readGpu()
      cleanup(() => {
        stopped = true
        clearTimeout(timer)
      })
    },
  )

  let previousDevice
  let noticeTimer
  const pendingNotices = []
  function advanceNotice() {
    notice.value = pendingNotices.shift() ?? null
    if (notice.value) noticeTimer = setTimeout(advanceNotice, 3500)
  }
  watch(
    [
      stats,
      streaming,
      interrupted,
      () => stats.value?.stalled,
      warningsEnabled,
      controllerConnected,
    ],
    ([sample, live, lost, , enabled, pad], [lastSample]) => {
      if (!live || lost || !enabled || (!desktop && document.hidden)) {
        problem.value = sampleWarning(null)
        if (!enabled) previousDevice = undefined
        clearTimeout(noticeTimer)
        pendingNotices.length = 0
        notice.value = null
        return
      }
      if (!sample) return
      if (sample !== lastSample || sample.stalled)
        problem.value = sampleWarning(sample, sample.targetFps || effective.value.fps)
      const type = sample.network ?? navigator.connection?.type
      const network = ['cellular', 'wifi'].includes(type) ? type : previousDevice?.network
      const current = { ...sample, pad, network, reduced: sample !== lastSample && sample.reduced }
      for (const event of gameNotices(current, previousDevice)) {
        if (event.key === notice.value?.key) notice.value = event
        else if (!pendingNotices.some((item) => item.key === event.key)) pendingNotices.push(event)
      }
      if (!notice.value) advanceNotice()
      previousDevice = current
    },
  )

  onScopeDispose(() => clearTimeout(noticeTimer))
  return { warning, gpuPercent }
}
