import { watch } from 'vue'

// Device IDs remain stable across reboots and render-node renumbering.
export function gpuLabel(devices, device) {
  return devices.some((other) => other.id !== device.id && other.name === device.name)
    ? device.name + ' · ' + device.id.slice(-6)
    : device.name
}

export function gpuChoices(devices, role, t, selected = 'auto') {
  const options = [
    { label: t('hosts.auto'), value: 'auto' },
    { label: t('hosts.cpu'), value: 'cpu' },
    ...devices
      .filter((device) => device.roles?.includes(role))
      .map((device) => ({ label: gpuLabel(devices, device), value: device.id })),
  ]
  if (!options.some((option) => option.value === selected)) {
    options.push({ label: t('hosts.missing'), value: selected, disable: true })
  }
  return options
}

// Wait only for active codec checks. The host can already serve files.
// Avoid polling when a host is offline or has no video devices.
export function useGpuRefresh(devices, refresh) {
  watch(
    () =>
      devices()
        ?.filter((d) => d.probing)
        .map((d) => d.id)
        .join('/'),
    (pending, _, cleanup) => {
      if (!pending) return
      let attempts = 0
      let stopped = false
      let timer
      async function poll() {
        try {
          await refresh()
        } catch {
          // A manual refresh is still available if the host goes offline.
        }
        if (!stopped && ++attempts < 12) timer = setTimeout(poll, 4000)
      }
      timer = setTimeout(poll, 4000)
      cleanup(() => {
        stopped = true
        clearTimeout(timer)
      })
    },
    { immediate: true },
  )
}
