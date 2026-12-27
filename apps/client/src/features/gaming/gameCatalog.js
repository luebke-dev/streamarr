import { api } from 'src/shared/api/client'

export async function getPlatforms({ libraryOnly = false } = {}) {
  const response = await api.get('/api/platforms', {
    params: libraryOnly ? { library_only: true } : undefined,
  })
  return response.data
}
