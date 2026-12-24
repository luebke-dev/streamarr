import { api } from 'src/shared/api/client'

export async function cloudConnection(command) {
  const result = command ? await api.post('/api/cloud', command) : await api.get('/api/cloud')
  return result.data
}

export async function cloudUsage() {
  return (await api.get('/api/cloud/usage')).data
}

export async function cloudBackup(command) {
  return (await api.post('/api/cloud/backups', command, { timeout: 3600000 })).data
}
