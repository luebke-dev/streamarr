import { api } from 'src/shared/api/client'

export async function searchGamesIgdb(query) {
  const response = await api.post('/api/games/search-igdb', { query })
  return response.data
}

export async function getPlatforms() {
  const response = await api.get('/api/platforms')
  return response.data
}

export async function getGamesLibraryConfig() {
  const response = await api.get('/api/libraries/games/config')
  return response.data
}
