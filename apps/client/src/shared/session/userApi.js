import { api } from 'src/shared/api/client'

export async function getCurrentUser(options) {
  const response = await api.get('/api/auth/me', options)
  return response.data
}

export async function updateUser(guid, userData) {
  const response = await api.put(`/api/users/${guid}`, userData)
  return response.data
}

export async function deleteUser(guid) {
  const response = await api.delete(`/api/users/${guid}`)
  return response.data
}

export async function updateUserPassword(guid, payload) {
  const response = await api.put(`/api/users/${guid}/password`, payload)
  return response.data
}
