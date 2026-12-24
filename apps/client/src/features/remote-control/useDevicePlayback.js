import { computed, onScopeDispose, ref, watch } from 'vue'
import { targetKey, watchDeviceRecovery } from 'src/shared/devices/onlineDevices'
import { useWebSocket } from 'src/shared/api/useWebSocket'

// Each user channel only carries that account's own devices. The game toolbar
// has its own selection but follows the same live events and fallback polling.
export function useDevicePlayback(remote, changed, visible = () => true) {
  const ws = useWebSocket()
  const key = computed(() => targetKey(remote.targetDevice))
  const cast = computed(() => remote.isNativeCastTarget(remote.targetDevice))
  const volume = ref(null)
  const failed = ref(false)
  const online = computed(() =>
    cast.value
      ? !!remote.targetDevice
      : !!remote.targetSession && !!remote.targetDevice?.is_ws_connected,
  )
  let lastEvent = 0

  watch(
    key,
    () => {
      volume.value = null
      failed.value = false
      lastEvent = 0
    },
    { flush: 'sync' },
  )
  watch(
    () => remote.targetNowPlaying?.volume,
    (value) => {
      if (Number.isFinite(value)) volume.value = value
    },
    { immediate: true },
  )

  function update(data) {
    if (!data?.device_id) return
    if (data.device_id !== remote.targetDevice?.device_id || cast.value) {
      changed?.(data)
      return
    }
    if (!remote.applyPlayback(data)) return
    lastEvent = Date.now()
    if (Number.isFinite(data.volume)) volume.value = data.volume
  }

  function refresh() {
    if (
      !key.value ||
      document.hidden ||
      remote.targetSessionLoading ||
      remote.targetCastStatusLoading
    )
      return
    if (cast.value) return remote.loadCastTargetStatus()
    return remote.loadTargetSession()
  }

  watch(
    [visible, key],
    ([active, id], _, cleanup) => {
      if (!active || !id) return
      const poll = () => {
        // Position events alone cannot restore button availability after a failed request.
        if (!remote.targetCapabilities || !lastEvent || Date.now() - lastEvent > 5000) refresh()
      }
      poll()
      const timer = setInterval(poll, 3000)
      const stopRecovery = watchDeviceRecovery(ws, refresh)
      cleanup(() => {
        clearInterval(timer)
        stopRecovery()
      })
    },
    { immediate: true },
  )
  ws.onGlobalEvent('device_playback', update)
  onScopeDispose(() => ws.offGlobalEvent('device_playback', update))

  function supported(command) {
    return online.value && remote.isCommandSupported(command)
  }

  async function send(command, payload) {
    const target = key.value
    if (!supported(command)) return false
    const ok = await (command === 'play_command'
      ? remote.sendPlayCommand([payload.guid], { startPositionSeconds: payload.position })
      : remote.sendRemoteCommand(command, payload))
    if (target !== key.value) return false
    failed.value = !ok
    return ok
  }
  return { key, cast, online, volume, failed, supported, send, refresh }
}
