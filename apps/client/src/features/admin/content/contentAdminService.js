import { api } from 'src/shared/api/client'

// --- Banners ---

export async function getBanners(params) {
  const response = await api.get('/api/banners', { params })
  return response.data
}

export async function getBanner(guid) {
  const response = await api.get(`/api/banners/${guid}`)
  return response.data
}

export async function createBanner(data) {
  const response = await api.post('/api/banners', data)
  return response.data
}

export async function updateBanner(guid, data) {
  const response = await api.put(`/api/banners/${guid}`, data)
  return response.data
}

export async function deleteBanner(guid) {
  const response = await api.delete(`/api/banners/${guid}`)
  return response.data
}

// --- Lists administration ---

export async function getAdminLists(params) {
  const response = await api.get('/api/lists/admin/all', { params })
  return response.data
}

export async function deleteAdminList(guid) {
  const response = await api.delete(`/api/lists/admin/${guid}`)
  return response.data
}
