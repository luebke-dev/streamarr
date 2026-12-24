import { api } from 'src/shared/api/client'

export async function listDevices(params) {
  const response = await api.get('/api/devices', { params })
  return response.data
}

export async function deleteDevice(guid, permanent) {
  const response = await api.delete(`/api/devices/${guid}`, {
    params: { permanent },
  })
  return response.data
}

export async function updateDevice(guid, payload) {
  const response = await api.put(`/api/devices/${guid}`, payload)
  return response.data
}

export async function getDeviceSession(guid) {
  const response = await api.get(`/api/devices/${guid}/session`)
  return response.data
}
