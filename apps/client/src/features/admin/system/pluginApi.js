import { api } from 'src/shared/api/client'

export async function getPluginRuntimePolicy() {
  const response = await api.get('/api/plugins/runtime-policy')
  return response.data
}

export async function getPluginRepositories() {
  const response = await api.get('/api/plugins/repositories')
  return response.data
}

export async function getInstalledPlugins() {
  const response = await api.get('/api/plugins/installed')
  return response.data
}

export async function getPluginValidation() {
  const response = await api.get('/api/plugins/validation')
  return response.data
}

export async function syncPluginRepository(repositoryId) {
  const response = await api.post(`/api/plugins/repositories/${repositoryId}/sync`)
  return response.data
}
