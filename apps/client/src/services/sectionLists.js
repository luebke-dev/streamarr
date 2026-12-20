import { cachedApiGet } from 'src/composables/useApiResponseCache'

const listCache = { ttlMs: 5 * 60_000, staleTtlMs: 30 * 60_000 }

export async function findSectionLists(params) {
  const { data } = await cachedApiGet('/api/lists', { params }, listCache)
  return data.items || []
}

export async function sectionListBySource(source) {
  const [list] = await findSectionLists({ owner: 'me', update_source: source, per_page: 1 })
  return list
}

export async function sectionListByGuid(guid) {
  const { data } = await cachedApiGet(`/api/lists/${guid}`, {}, listCache)
  return data
}

// Scope in the query so unrelated items cannot consume the first page of a mixed list.
export async function sectionListItems(guid, mediaType, limit = 20) {
  const params = { per_page: Math.max(1, Math.min(100, Number(limit) || 20)) }
  if (mediaType) params.library_type = mediaType
  const { data } = await cachedApiGet(
    `/api/lists/${guid}/items`,
    { params },
    { ttlMs: 2 * 60_000, staleTtlMs: 30 * 60_000 },
  )
  return (data.items || [])
    .filter((entry) => entry.item_data)
    .map(({ item_data: item, item_guid, item_type }) => ({
      ...item,
      guid: item.guid || item_guid,
      type: item.type || item_type,
    }))
}
