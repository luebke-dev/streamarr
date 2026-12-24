import { reactive, shallowRef, watch } from 'vue'
import { useInterval } from 'src/composables/useInterval'
import {
  getDownloaderWireGuard,
  saveDownloaderWireGuard,
} from 'src/services/acquisitionAdminService'

// Share one status read per bundled service between the list and the editor.
// The selected file and its contents belong exclusively to the open form.
function createTunnel(profile) {
  let revision = 0
  const tunnel = reactive({ profile, status: null, reading: false, saving: false, refresh, apply })

  async function refresh() {
    if (tunnel.reading || tunnel.saving) return
    const request = ++revision
    tunnel.reading = true
    try {
      const current = await getDownloaderWireGuard(profile)
      if (request === revision) tunnel.status = current
    } catch {
      if (request === revision) tunnel.status = null
    } finally {
      if (request === revision) tunnel.reading = false
    }
  }

  async function apply(payload) {
    // An earlier poll must not overwrite the response to a profile change.
    revision++
    tunnel.reading = false
    tunnel.saving = true
    try {
      tunnel.status = await saveDownloaderWireGuard(profile, payload)
    } finally {
      tunnel.saving = false
    }
  }

  return tunnel
}

export function useDownloaderTunnels(services) {
  const tunnels = shallowRef(new Map())
  watch(
    services,
    (discovered) => {
      const active = new Map()
      for (const { profile, detected } of discovered) {
        if (!profile || !detected) continue
        const tunnel = tunnels.value.get(profile) ?? createTunnel(profile)
        active.set(profile, tunnel)
        tunnel.refresh()
      }
      tunnels.value = active
    },
    { immediate: true },
  )

  useInterval(
    () => {
      if (document.hidden) return
      for (const tunnel of tunnels.value.values()) {
        if (!tunnel.status || tunnel.status.enabled) tunnel.refresh()
      }
    },
    5000,
    { immediate: true },
  )

  return tunnels
}
