import { api } from 'src/shared/api/client'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { displayPreferences } from 'src/shared/api/displayPreferences'

const homeLayout = '/api/page-layouts/slug/home/rendered'

export async function getHomeLayout() {
  const { data } = await api.get(homeLayout)
  return data
}

const { path, read: readHomePreferences, save: saveHomePreferences } = displayPreferences('home')
export { readHomePreferences, saveHomePreferences }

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
      : homeLayout,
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
