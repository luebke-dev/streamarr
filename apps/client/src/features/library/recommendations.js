import { api } from 'src/shared/api/client'

export async function setRecommendationPreference(guid, hidden) {
  return (await api.put(`/api/media/${guid}/recommendation`, null, { params: { hidden } })).data
}

export async function getSimilarMedia(guid, limit, signal) {
  const response = await api.get(`/api/media/${guid}/similar`, {
    params: { limit },
    signal,
  })
  return response.data
}

export async function getMovieCollection(guid, signal) {
  return (await api.get(`/api/media/${guid}/collection`, { signal })).data
}
