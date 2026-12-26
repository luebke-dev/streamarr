import { api } from 'src/shared/api/client'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { collectPages } from 'src/shared/api/collectPages'

export const RELEASE_RADAR = 'music:release-radar'

export async function listPage(params, cache) {
  const url = '/api/lists'
  const { data } = cache
    ? await cachedApiGet(url, { params }, cache)
    : await api.get(url, { params })
  return data
}

export function allLists(params = {}, current) {
  return collectPages((page) => listPage({ ...params, page, per_page: 100 }), current)
}
