/**
 * useSectionData — shared data layer for page-layout section components.
 *
 * Two responsibilities, both previously copy-pasted across ~7 *Section.vue
 * components:
 *
 *   1. The load/`rendered_items` short-circuit pattern: when the backend has
 *      pre-rendered a section's items they are used verbatim; otherwise a
 *      per-section `loader` fetches them. Loading state, error handling and the
 *      section replacement are handled here once.
 *
 *   2. A single filter -> payload / query-param mapping, so the search API
 *      payload and the "see all" `/search` URL are always derived from the same
 *      definition instead of two hand-maintained copies.
 */
import { computed, ref, shallowRef, watch } from 'vue'
import { itemsForLibrary } from 'src/shared/composables/useMediaFormatters'
import { logger } from 'src/shared/utils/logger'
import { FILTER_KEYS, FILTER_ONLY_KEYS } from 'src/features/search/searchOptions'
import { buildSearchPayload as buildSearchPayloadCore } from 'src/features/search/searchPayload'

const toGetter = (value) => (typeof value === 'function' ? value : () => value)

/**
 * @param {Object}   opts
 * @param {Function|Object} opts.section      Section object or getter returning it.
 * @param {Function|string} [opts.mediaType]  Page-level media type or getter.
 * @param {Function}        opts.loader       async () => items[] (no-rendered path).
 * @param {Function}        [opts.mapRendered] (renderedItems[]) => items[].
 * @param {boolean}         [opts.clearOnError=true] Reset items to [] when loader throws.
 * @param {Function}        [opts.watchSources] Custom watch source getter.
 * @param {boolean}         [opts.immediate=true] Load on mount.
 */
export function useSectionData({
  section,
  mediaType,
  loader,
  mapRendered,
  clearOnError = true,
  watchSources,
  immediate = true,
} = {}) {
  const getSection = toGetter(section)
  const getMediaType = toGetter(mediaType ?? null)

  const rows = shallowRef([])
  const items = computed(() => itemsForLibrary(rows.value, getMediaType()))
  const loading = ref(false)
  let generation = 0

  const hasRenderedItems = computed(() =>
    Object.prototype.hasOwnProperty.call(getSection() || {}, 'rendered_items'),
  )

  async function load() {
    const request = ++generation
    const sec = getSection() || {}

    if (hasRenderedItems.value) {
      const rendered = sec.rendered_items || []
      rows.value = mapRendered ? mapRendered(rendered) : rendered
      loading.value = false
      return
    }

    loading.value = true
    try {
      const loaded = await loader()
      if (request === generation) rows.value = loaded || []
    } catch (error) {
      if (request !== generation) return
      logger.error('Error loading section items:', error)
      if (clearOnError) rows.value = []
    } finally {
      if (request === generation) loading.value = false
    }
  }

  const defaultWatch = () => {
    const sec = getSection() || {}
    return [getMediaType(), sec.config, sec.rendered_items]
  }

  // Layout responses and editor saves replace rows. Use rendered data on the
  // first paint instead of mounting an empty row and walking all its metadata.
  watch(watchSources || defaultWatch, load, { immediate })

  return { items, loading, hasRenderedItems, load }
}

/**
 * Build the POST /api/search/ payload from a section's `filters` object.
 * Thin wrapper over the shared {@link buildSearchPayloadCore} that pins the
 * section-specific contract (per_page 10, search_type derived from media_type,
 * the `genres` array, no search-page-only *_ids / exclude_* filters). Shares a
 * single definition with {@link buildSearchQueryParams} so the fetched items
 * and the "see all" link can never drift apart.
 *
 * @param {Object} filters               config.filters
 * @param {Object} [opts]
 * @param {string} [opts.mediaType]      Page-level media type fallback.
 * @param {number} [opts.perPage=10]
 * @param {number} [opts.page=1]
 */
export function buildSearchPayload(filters, { mediaType = null, perPage = 10, page = 1 } = {}) {
  const availability = ['local', 'releases'].includes(filters?.availability)
    ? filters.availability
    : 'ready'
  return buildSearchPayloadCore(
    { ...filters, availability },
    {
      mediaType,
      perPage,
      page,
      deriveSearchType: true,
      extendedFilters: false,
    },
  )
}

// Reuse the section request and only expose filters understood by the search page.
// Paging and the section's item limit must never truncate the full result.
export function buildSearchQueryParams(filters) {
  const request = buildSearchPayload(filters)
  const params = new URLSearchParams()
  if (request.query?.trim()) params.set('q', request.query.trim())
  for (const key of FILTER_KEYS) {
    const value = request[key]
    if (value != null) params.set(key, String(value))
  }
  // An unfiltered section still needs a browse order. Relevance alone requires a query.
  if (
    !params.has('q') &&
    !FILTER_ONLY_KEYS.some((key) => key !== 'availability' && params.has(key)) &&
    (!params.has('sort_by') || params.get('sort_by') === '_score')
  ) {
    params.set('sort_by', 'created_at')
  }
  return params
}
