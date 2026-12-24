import { api } from 'src/shared/api/client'

// All consumers need the same list, including devices beyond the first page.
export async function getMyDevices() {
  const devices = []
  for (let page = 1; ; page++) {
    const { data } = await api.get('/api/devices/me', { params: { page, page_size: 100 } })
    const { items = [], total } = data
    devices.push(...items)
    if (!items.length || !total || devices.length >= total) return devices
  }
}

export async function discoverCastTargets(params = {}, signal) {
  const response = await api.get('/api/cast/discover', { params, signal, timeout: 8000 })
  return response.data
}

export async function updateMyDevice(guid, payload) {
  const response = await api.put(`/api/devices/me/${guid}`, payload)
  return response.data
}

/**
 * Registers what this device can actually play with the server.
 *
 * Separate from `updateMyDevice` because the backend keeps capabilities in their own field
 * (`device_info.capabilities`) and validates them against a schema — sending them as part of
 * the general device patch would be silently dropped.
 */
export async function updateMyDeviceCapabilities(guid, capabilities) {
  const response = await api.put(`/api/devices/me/${guid}/capabilities`, capabilities)
  return response.data
}

export async function removeMyDevice(guid) {
  const response = await api.delete(`/api/devices/me/${guid}`)
  return response.data
}

export async function approveDevicePairing({ challenge, slotId }, signal) {
  const { data } = await api.post('/api/auth/qr/approve', { challenge, slot: slotId }, { signal })
  return data.grant
}
