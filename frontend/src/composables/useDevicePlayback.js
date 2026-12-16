import { onScopeDispose, ref, watch } from 'vue'
import { useWebSocket } from './useWebSocket'

// Each user channel only carries that account's own devices.
export function useDevicePlayback(remote, changed) {
  const ws = useWebSocket()
  const volume = ref(null)
  const lastEvent = ref(0)
  watch(() => remote.targetSession?.now_playing?.volume, value => {
    if (Number.isFinite(value)) volume.value = value
  }, { immediate: true })
  function reset() {
    volume.value = null
    lastEvent.value = 0
  }
  function update(data) {
    if (!data?.device_id) return
    if (data.device_id !== remote.targetDevice?.device_id) {
      changed?.(data)
      return
    }
    const session = remote.targetSession
    if (!session || Date.parse(data.updated_at) < Date.parse(session.now_playing?.updated_at))
      return
    lastEvent.value = Date.now()
    remote.applyPlayback(data)
    if (Number.isFinite(data.volume)) volume.value = data.volume
  }
  ws.onGlobalEvent('device_playback', update)
  onScopeDispose(() => ws.offGlobalEvent('device_playback', update))
  return { volume, lastEvent, reset }
}
