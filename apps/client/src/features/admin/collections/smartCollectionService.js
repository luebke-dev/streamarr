import { adminResource } from 'src/features/admin/common/adminResource'
import { api } from 'src/shared/api/client'

const BASE = '/api/smart-collections'

export async function listBuilders() {
  const { data } = await api.get(`${BASE}/builders`)
  return data
}

export const {
  list: listSmartCollections,
  create: createSmartCollection,
  update: updateSmartCollection,
  remove: deleteSmartCollection,
} = adminResource(BASE)

export async function runSmartCollectionNow(guid) {
  const { data } = await api.post(`${BASE}/${guid}/run`)
  return data
}

export async function listSmartCollectionRuns(guid, limit = 20) {
  const { data } = await api.get(`${BASE}/${guid}/runs`, { params: { limit } })
  return data
}
