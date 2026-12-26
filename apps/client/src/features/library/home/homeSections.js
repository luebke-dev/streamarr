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

// Layouts contain catalog rows. Live sessions and playback progress are read
// separately and must not wait for, or inherit, the catalog's lifetime.
const layoutOptions = { ttlMs: 30_000, staleTtlMs: 30 * 60_000 }

// The editor needs disabled and empty sections. Keep that variant in its own cache entry.
function requestLayout(admin, mediaType, options) {
  return cachedApiGet(
    mediaType
      ? '/api/page-layouts/media-type/' + mediaType.toLowerCase() + '/rendered'
      : homeLayout,
    admin ? { params: { include_empty: true } } : {},
    { ...options, conditional: true },
  )
}

// Begin the same account-scoped request while the route modules are loading.
// The page joins the request in flight or uses the result from the shared cache.
export function preparePageLayout(admin, mediaType) {
  return requestLayout(admin, mediaType, { ...layoutOptions, waitForRefresh: true }).catch(
    () => null,
  )
}

export async function loadPageSections(
  admin,
  applyLayout,
  applyPreferences,
  mediaType = null,
  refresh = false,
) {
  async function load(request, apply) {
    let refreshed = false
    const response = await request({
      ...layoutOptions,
      revalidate: refresh,
      onRefresh(data) {
        refreshed = true
        apply(data)
      },
    })
    // An immediate network response may already have won the race with IndexedDB.
    if (!refreshed) apply(response.data)
  }

  if (!mediaType) {
    void load(
      (options) => cachedApiGet(path, {}, options),
      (data) => applyPreferences(data?.custom || {}),
    ).catch(() => {})
  }
  await load((options) => requestLayout(admin, mediaType, options), applyLayout)
}

// Only rearrange the authorized layout. New rows appear after explicitly sorted ones.
export function arrangeHome(sections, custom = {}, includeHidden = false) {
  const order = new Map((Array.isArray(custom.order) ? custom.order : []).map((id, i) => [id, i]))
  const hidden = new Set(Array.isArray(custom.hidden) ? custom.hidden : [])
  return sections
    .filter((s) => s.is_enabled && (includeHidden || !hidden.has(s.guid)))
    .sort((a, b) => (order.get(a.guid) ?? Infinity) - (order.get(b.guid) ?? Infinity))
}
