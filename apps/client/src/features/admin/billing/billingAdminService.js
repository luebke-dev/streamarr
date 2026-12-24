import { api } from 'src/shared/api/client'

// --- Subscription packages ---

export async function getPackage(guid) {
  const response = await api.get(`/api/subscriptions/packages/${guid}`)
  return response.data
}

export async function createPackage(payload) {
  const response = await api.post('/api/subscriptions/packages', payload)
  return response.data
}

export async function updatePackage(guid, payload) {
  const response = await api.put(`/api/subscriptions/packages/${guid}`, payload)
  return response.data
}

export async function deletePackage(guid) {
  const response = await api.delete(`/api/subscriptions/packages/${guid}`)
  return response.data
}

// --- Vouchers ---

export async function getVouchers() {
  const response = await api.get('/api/vouchers')
  return response.data
}

export async function createVoucher(payload) {
  const response = await api.post('/api/vouchers', payload)
  return response.data
}

export async function batchCreateVouchers(payload) {
  const response = await api.post('/api/vouchers/batch', payload)
  return response.data
}

export async function updateVoucher(guid, payload) {
  const response = await api.patch(`/api/vouchers/${guid}`, payload)
  return response.data
}

export async function deleteVoucher(guid) {
  const response = await api.delete(`/api/vouchers/${guid}`)
  return response.data
}

export async function exportVouchersCsv() {
  const response = await api.get('/api/vouchers/export.csv', { responseType: 'blob' })
  return response.data
}
