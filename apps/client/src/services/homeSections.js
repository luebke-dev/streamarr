import { cachedApiGet, invalidateApiCache } from 'src/composables/useApiResponseCache'
import { api } from 'boot/axios'
const path = '/api/users/me/display-preferences/home'
export async function readHomePreferences() {
  const { data } = await api.get(path)
  return data?.custom || {}
}
export async function saveHomePreferences(custom) {
  const result = await api.put(path, { custom, preference_id: 'home' })
  invalidateApiCache(path)
  return result
}

// The editor needs disabled and empty sections. Keep that variant in its own cache entry.
export async function loadPageSections(admin, applyLayout, applyPreferences, mediaType = null) {
  const options = { revalidate: true, staleTtlMs: 30 * 60_000 }
  async function load(url, config, apply) {
    let refreshed = false
    const response = await cachedApiGet(url, config, {
      ...options,
      onRefresh(data) {
        refreshed = true
        apply(data)
      },
    })
    // An immediate network response may already have won the race with IndexedDB.
    if (!refreshed) apply(response.data)
  }
  if (!mediaType)
    void load(path, {}, (data) => applyPreferences(data?.custom || {})).catch(() => {})
  await load(
    mediaType
      ? '/api/page-layouts/media-type/' + mediaType.toLowerCase() + '/rendered'
      : '/api/page-layouts/slug/home/rendered',
    admin ? { params: { include_empty: true } } : {},
    applyLayout,
  )
}
// Only rearrange the authorized layout. New rows appear after explicitly sorted ones.
export function arrangeHome(sections, custom = {}, includeHidden = false) {
  const order = new Map((Array.isArray(custom.order) ? custom.order : []).map((id, i) => [id, i]))
  const hidden = new Set(Array.isArray(custom.hidden) ? custom.hidden : [])
  return sections
    .filter((s) => s.is_enabled && (includeHidden || !hidden.has(s.guid)))
    .sort((a, b) => (order.get(a.guid) ?? Infinity) - (order.get(b.guid) ?? Infinity))
}
