import { api } from 'src/shared/api/client'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { invalidateApiCache } from 'src/shared/api/responseCache'
import { displayPreferences } from 'src/shared/api/displayPreferences'

function layoutPath(mediaType) {
  return '/api/page-layouts/' + (mediaType ? 'media-type/' + mediaType.toLowerCase() : 'slug/home')
}

function definition({ guid, title, section_type, config, is_enabled }) {
  return { guid, title, section_type, config, is_enabled }
}

export async function pageDefinition(mediaType, defaults = false) {
  const { data } = await api.get(layoutPath(mediaType), defaults ? { params: { defaults } } : {})
  return (data.sections ?? []).map(definition)
}

export async function savePageSections(mediaType, rows) {
  const id = mediaType ? 'library-' + mediaType.toLowerCase() : 'home'
  // Reset releases this page's override so it follows the shared defaults again.
  await displayPreferences(id).save(rows === null ? {} : { sections: rows.map(definition) })
  await invalidateApiCache(layoutPath(mediaType) + '/rendered')
}

// Catalog data is account-scoped. The API applies the user's sections before selecting titles.
const layoutOptions = { ttlMs: 30_000, staleTtlMs: 30 * 60_000 }

function requestLayout(mediaType, options, continuing = []) {
  const url = layoutPath(mediaType) + '/rendered'
  if (continuing.length) {
    return api.get(url, { params: { continuing }, paramsSerializer: { indexes: null } })
  }
  return cachedApiGet(
    url,
    {},
    {
      ...layoutOptions,
      ...options,
      conditional: true,
      cacheVersion: 'selection-v4',
    },
  )
}

export function preparePageLayout(mediaType) {
  return requestLayout(mediaType, { waitForRefresh: true }).catch(() => null)
}

export async function loadPageSections(
  applyLayout,
  mediaType = null,
  refresh = false,
  continuing = [],
) {
  let refreshed = false
  const response = await requestLayout(
    mediaType,
    {
      revalidate: refresh,
      onRefresh(data) {
        refreshed = true
        applyLayout(data)
      },
    },
    continuing,
  )
  // An immediate network response may already have won the race with IndexedDB.
  if (!refreshed) applyLayout(response.data)
}
