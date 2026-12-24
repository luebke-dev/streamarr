import { api } from 'src/shared/api/client'

export async function reportPlaybackProblem(mediaUuid, payload) {
  const response = await api.post(`/api/acquisition/item/${mediaUuid}/issues`, payload)
  return response.data
}
