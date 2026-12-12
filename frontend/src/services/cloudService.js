import { api } from 'boot/axios'

export async function cloudConnection(command) {
  const result = command ? await api.post('/api/cloud', command) : await api.get('/api/cloud')
  return result.data
}

export async function cloudUsage() {
  return (await api.get('/api/cloud/usage')).data
}
