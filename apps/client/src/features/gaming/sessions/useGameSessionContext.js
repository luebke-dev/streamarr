import { computed, ref, watch } from 'vue'
import { useInterval } from 'src/shared/composables/useInterval'
import { formatTime } from 'src/shared/composables/useMediaFormatters'
import { companionForSession, publishGameContext } from 'src/features/gaming/sessions/gameSessions'

export function useGameSessionContext({
  localPlayer,
  stats,
  gameVideo,
  exiting,
  sessionId,
  active,
  account,
  attached,
  onOwnershipChange,
  onDisconnect,
}) {
  const deviceState = ref(null)
  const devices = computed(() =>
    Object.entries(deviceState.value?.clients || {}).map(([id, row]) => ({ id, ...row })),
  )
  const listening = computed(() => !deviceState.value || deviceState.value.owner === localPlayer.id)
  const deviceBusy = ref(false)
  const deviceError = ref(false)
  let sessionOrigin
  const sessionTime = ref('')
  const localTime = ref('')
  function tickSession() {
    const now = new Date()
    localTime.value = [now.getHours(), now.getMinutes()]
      .map((n) => String(n).padStart(2, '0'))
      .join(':')
    if (sessionOrigin == null) return
    const seconds = Math.max(0, Math.floor((performance.now() - sessionOrigin) / 1000))
    sessionTime.value =
      seconds < 3600 ? '0:' + formatTime(seconds).padStart(5, '0') : formatTime(seconds)
  }
  const sessionClock = useInterval(tickSession, 1000, { runImmediately: true })

  let shared = false
  let restored = false
  let pending
  let generation = 0

  async function restore(id, version) {
    const media = await companionForSession(id, true).catch(() => null)
    if (media && version === generation && listening.value) await gameVideo.value?.restore(media)
  }

  async function publish(action, target, version) {
    const id = sessionId()
    const parked = action === 'leave'
    const wasListening = listening.value
    const media = gameVideo.value?.snapshot?.()
    let report
    if (wasListening && media !== undefined) {
      if (media) report = { ...media, parked }
      else if (shared) report = null
    }
    const response = await publishGameContext(id, stats.value, report, {
      ...localPlayer,
      action: !deviceState.value && action === 'pulse' ? 'join' : action,
      target,
    })
    if (version !== generation) return false
    const elapsed = response?.elapsed_seconds ?? response
    if (Number.isFinite(elapsed)) {
      sessionOrigin = Math.min(sessionOrigin ?? Infinity, performance.now() - elapsed * 1000)
      tickSession()
    }
    if (parked) return true
    if (media !== undefined && wasListening) shared = Boolean(media)
    if (response?.devices) deviceState.value = response.devices
    const stopId = response?.devices?.stop_playback_id
    if (stopId && listening.value && report?.playback_id === stopId) {
      const current = gameVideo.value?.snapshot?.()
      if (current?.playback_id === stopId && !current.paused) gameVideo.value.close()
    }
    const remoteLeave = deviceState.value?.clients[localPlayer.id]?.disconnect
    if (wasListening !== listening.value || remoteLeave) {
      onOwnershipChange()
      if (!listening.value) {
        shared = false
        gameVideo.value?.close?.()
      }
    }
    if (remoteLeave) {
      if (!exiting.value) void onDisconnect()
    } else if (listening.value && (!wasListening || (attached() && !restored))) {
      restored = true
      await restore(id, version)
    }
    return true
  }

  // Coalesce timer ticks. Commands must wait for the in-flight response so
  // a late heartbeat cannot undo a transfer or a deliberate detach.
  async function send(action = 'pulse', target) {
    const version = generation
    while (pending && version === generation) {
      if (action === 'pulse') return
      await pending
    }
    if (version !== generation || !active() || !sessionId() || !account()) return false
    const request = publish(action, target, version).catch(() => false)
    pending = request
    try {
      return await request
    } finally {
      if (pending === request) pending = undefined
    }
  }

  async function deviceCommand(action, target) {
    if (deviceBusy.value) return
    const version = generation
    deviceBusy.value = true
    deviceError.value = false
    try {
      const ok = await send(action, target)
      if (version === generation) deviceError.value = !ok
    } finally {
      if (version === generation) deviceBusy.value = false
    }
  }

  function reportCompanion() {
    if (!exiting.value) void send()
  }
  const pulse = useInterval(reportCompanion, 2500)
  watch(
    [sessionId, account, active],
    ([id, user, playing], old, cleanup) => {
      if (old[0] !== id || old[1] !== user) {
        sessionOrigin = null
        sessionTime.value = ''
        deviceState.value = null
        shared = restored = false
      }
      if (!playing || !id || !user) return
      cleanup(() => {
        generation++
        pending = undefined
        deviceBusy.value = deviceError.value = false
        pulse.stop()
      })
      pulse.start()
      void send()
    },
    { immediate: true, flush: 'sync' },
  )

  return {
    deviceState,
    devices,
    listening,
    deviceBusy,
    deviceError,
    deviceCommand,
    localTime,
    sessionTime,
    sessionClock,
    reportCompanion,
    flushContext: () => send('leave'),
  }
}
