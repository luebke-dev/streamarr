import { reactive, shallowRef, watch } from 'vue'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import {
  getDownloaderStatus,
  setDownloaderPaused,
  setDownloaderSpeedLimit,
  saveDownloaderWireGuard,
} from 'src/features/admin/acquisition/acquisitionAdminService'

// Only Streamarr calls the signed service API. The downloader maintains its
// own cached exit address, shared by every administrator and device.
function createMonitor(target, visible) {
  let pending
  const monitor = reactive({
    target,
    snapshot: null,
    get status() {
      return this.snapshot?.wireguard ?? null
    },
    reading: false,
    saving: false,
    changing: false,
    error: null,
    refresh,
    apply,
    change,
    setLimit,
    stop,
  })
  function stop() {
    pending?.abort()
    pending = null
    monitor.reading = false
  }

  async function refresh() {
    if (pending || monitor.saving || monitor.changing || !visible()) return
    const request = new AbortController()
    pending = request
    monitor.reading = true
    try {
      const data = await getDownloaderStatus(target, request.signal)
      if (!request.signal.aborted) monitor.snapshot = data
    } catch {
      if (!request.signal.aborted) monitor.snapshot = null
    } finally {
      if (pending === request) {
        pending = null
        monitor.reading = false
      }
    }
  }

  async function apply(payload) {
    stop()
    monitor.saving = true
    try {
      const wireguard = await saveDownloaderWireGuard(target, payload)
      if (monitor.snapshot) monitor.snapshot.wireguard = wireguard
    } finally {
      monitor.saving = false
      if (!monitor.snapshot) await refresh()
    }
  }

  function change(guid, paused) {
    return control(guid, 'paused', paused, setDownloaderPaused)
  }
  function setLimit(guid, kbps) {
    return control(guid, 'speed_limit_kbps', kbps, setDownloaderSpeedLimit)
  }

  async function control(guid, field, value, send) {
    if (!guid || monitor.changing || monitor.saving || !monitor.snapshot) return false
    stop()
    monitor.changing = true
    monitor.error = null
    try {
      const response = await send(guid, value)
      if (response[field] !== value) throw new Error('Queue state not confirmed')
      monitor.snapshot[field] = value
      return true
    } catch (error) {
      monitor.error = error.response?.status === 409 ? 'storage' : 'controlFailed'
      return false
    } finally {
      monitor.changing = false
      await refresh()
    }
  }
  return monitor
}

export function useDownloaderStatus(inventory) {
  const monitors = shallowRef(new Map())
  const each = (fn) => Array.from(monitors.value.values(), fn)
  const { visible } = usePageRefresh(
    // A slow service must not delay the next refresh of a healthy one.
    () => {
      each((monitor) => monitor.refresh())
    },
    5000,
    { immediate: true, pause: () => each((monitor) => monitor.stop()) },
  )
  watch(
    inventory,
    (entries) => {
      const active = new Map()
      for (const { key, service, entry } of entries) {
        const target = service?.profile ?? entry?.guid
        if (!target || (service && !service.detected)) continue
        const existing = monitors.value.get(key)
        if (existing?.target === target) {
          active.set(key, existing)
          continue
        }
        existing?.stop()
        const monitor = createMonitor(target, visible)
        active.set(key, monitor)
        void monitor.refresh()
      }
      for (const [key, monitor] of monitors.value) {
        if (!active.has(key)) monitor.stop()
      }
      monitors.value = active
    },
    { immediate: true },
  )
  return monitors
}
