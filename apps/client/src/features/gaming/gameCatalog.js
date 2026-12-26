import { api } from 'src/shared/api/client'

export async function searchGamesIgdb(query) {
  const response = await api.post('/api/games/search-igdb', { query })
  return response.data
}

export async function getPlatforms({ libraryOnly = false } = {}) {
  const response = await api.get('/api/platforms', {
    params: libraryOnly ? { library_only: true } : undefined,
  })
  return response.data
}
