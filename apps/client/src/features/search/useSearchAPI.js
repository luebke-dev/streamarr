import { mergeSearchHits } from 'src/features/search/mergeSearchHits'
import { computed, ref, shallowRef, onMounted, onUnmounted } from 'vue'
import { isMusicCategory, missingMusic, recoverMusic } from './musicSearch'
import { searchWithPreview } from './searchPreview'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { logger } from 'src/shared/utils/logger'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { resolveMediaSelection } from 'src/features/library/mediaService'
import { buildSearchPayload as buildPayload } from 'src/features/search/searchPayload'

// Keep both the shared filter-object API and the original search-box signature.
export function buildSearchPayload(query, filters = {}, options = {}) {
  if (query && typeof query === 'object') return buildPayload(query, filters)
  return buildPayload({ ...filters, query: query?.trim() }, options)
}

const sourceTypes = new Map([
  ['tmdb_movies', 'movies'],
  ['tmdb_shows', 'shows'],
  ['igdb_games', 'games'],
  ['openlibrary_books', 'books'],
])

function incompleteSections(response, musicErrors) {
  if (!response?.partial) return []
  if (!response?.errors?.length) return ['unknown']
  return [
    ...new Set(
      response.errors.map((key) =>
        musicErrors.includes(key) ? 'music' : sourceTypes.get(key) || 'unknown',
      ),
    ),
  ]
}

/**
 * Composable that owns the search-results data layer:
 *
 * - reactive results / list-results / loading / source state
 * - performSearch(query, filters) with AbortController-based cancellation
 * - navigateToResult(result) (handles in-library, get-or-import, push)
 * - WebSocket subscription for live `media_imported` events
 *
 * Lifecycle (subscription, abort) is wired up automatically via
 * onMounted / onUnmounted.
 */
export function useSearchAPI(router) {
  const $q = useQuasar()
  const { t } = useI18n()
  const { subscribe, unsubscribe } = useWebSocket()

  // Search results state
  const openingResult = shallowRef(null)
  const searchResults = shallowRef([])
  const listResults = shallowRef([])
  const totalResults = ref(0)
  const searchSource = ref(null)
  const incompleteTypes = ref([])
  const loadingCatalog = ref(false)
  const loading = ref(false)

  // Pagination / facets
  const PER_PAGE = 50
  const currentPage = ref(1)
  const totalPages = ref(0)
  const loadingMore = ref(false)
  /** Media-type counts for the type tabs: { movies: 12, shows: 3, … } */
  const typeCounts = ref({})
  let lastSearch = { query: null, filters: {} }

  const pagination = {
    searchResults,
    listResults,
    totalResults,
    searchSource,
    incompleteTypes,
    currentPage,
    totalPages,
    typeCounts,
  }
  function snapshot() {
    return Object.fromEntries(Object.entries(pagination).map(([key, state]) => [key, state.value]))
  }
  function resume(saved, query, filters) {
    searchAbortController?.abort()
    loadingCatalog.value = false
    for (const [key, state] of Object.entries(pagination)) state.value = saved[key]
    lastSearch = { query, filters }
  }

  let searchAbortController = null
  let wsHandler = null

  function notifyError(messageKey, error) {
    logger.error(`[Search] ${messageKey}:`, error)
    $q.notify({
      type: 'negative',
      message: t(messageKey),
      timeout: 4000,
    })
  }

  function addMusic(hits) {
    const merged = mergeSearchHits(searchResults.value, hits)
    const added = merged.length - searchResults.value.length
    searchResults.value = merged
    totalResults.value += added
    if (added && typeCounts.value.music != null) typeCounts.value.music += added
  }

  function cancelSearch() {
    searchAbortController?.abort()
    loadingCatalog.value = loadingMore.value = loading.value = false
  }

  /**
   * Run a search.
   *
   * @param {string|null} query
   * @param {Object} filters
   * @param {Object} [opts]
   * @param {number} [opts.page=1]      Page to fetch.
   * @param {boolean} [opts.append=false]  Append to the current results (load more)
   *                                       instead of replacing them.
   */
  async function performSearch(query, filters = {}, { page = 1, append = false } = {}) {
    if (!append) openingResult.value = null
    cancelSearch()
    searchAbortController = new AbortController()
    const signal = searchAbortController.signal

    let preview = false
    const music = isMusicCategory(filters.media_type)
    lastSearch = { query, filters }
    if (append) loadingMore.value = true
    else {
      incompleteTypes.value = []
      loading.value = true
      totalPages.value = 0
      typeCounts.value = {}
    }
    try {
      // The search page keeps the URL-derived contract: string/array filters,
      // search_type always 'all', and the trimmed text query. Facets are opt-in
      // and drive the type tabs.
      const payload = buildSearchPayload(query, filters, {
        page,
        perPage: PER_PAGE,
        withFacets: !append,
      })

      const response = await searchWithPreview(payload, signal, (batch) => {
        if (signal.aborted) return
        searchResults.value = mergeSearchHits(preview ? searchResults.value : [], batch.hits)
        preview = true
        totalResults.value = searchResults.value.length
        currentPage.value = 1
        listResults.value = []
        searchSource.value = batch.source || null
        loading.value = false
        loadingCatalog.value = true
      })
      const hits = response?.hits || []
      if (signal.aborted) return
      const keepLocal =
        preview && (response?.partial || !hits.length) && !(response?.total_pages > 1)
      searchResults.value = mergeSearchHits(append || keepLocal ? searchResults.value : [], hits)
      totalResults.value = keepLocal ? searchResults.value.length : (response?.total ?? hits.length)
      currentPage.value = response?.page ?? page
      totalPages.value = response?.total_pages ?? 0
      searchSource.value = response?.source || null
      const missing = missingMusic(response)
      incompleteTypes.value = incompleteSections(response, missing)
      loadingCatalog.value = Boolean(
        missing.length &&
        payload.query &&
        !append &&
        totalPages.value <= 1 &&
        isMusicCategory(payload.media_type),
      )
      if (loadingCatalog.value) {
        recoverMusic(payload, missing, signal, addMusic, (incomplete) => {
          loadingCatalog.value = false
          if (!incomplete) {
            incompleteTypes.value = incompleteTypes.value.filter((type) => type !== 'music')
          }
        })
      }

      // Facets come back only from paths that can count exactly. When they are
      // absent the tabs simply render without counts rather than guessing.
      const typeFacets = response?.facets?.types
      if (!append) {
        typeCounts.value = Array.isArray(typeFacets)
          ? Object.fromEntries(typeFacets.map((f) => [f.key, f.doc_count]))
          : {}
      }

      // List hits belong to the query, not to a page of media results.
      if (!append) listResults.value = response?.list_hits || []
    } catch (error) {
      if (signal.aborted || error.code === 'ERR_CANCELED' || error.name === 'CanceledError') return
      loadingCatalog.value = false
      if (preview && ![401, 403].includes(error.response?.status)) {
        incompleteTypes.value = [music ? 'music' : 'unknown']
        return
      }
      notifyError('searchResultsPage.searchFailed', error)
      // A failed "load more" keeps the results the user already has.
      if (!append) {
        searchResults.value = []
        listResults.value = []
        totalResults.value = 0
        totalPages.value = 0
      }
    } finally {
      if (searchAbortController?.signal === signal) {
        loading.value = false
        loadingMore.value = false
      }
    }
  }

  /** True while more pages exist for the current search. */
  const hasMore = computed(() => currentPage.value < totalPages.value)

  /** Fetch the next page and append it to the current results. */
  async function loadMore() {
    if (!hasMore.value || loading.value || loadingMore.value) return
    await performSearch(lastSearch.query, lastSearch.filters, {
      page: currentPage.value + 1,
      append: true,
    })
  }

  async function navigateToResult(result) {
    // A second tap must not compete for the same import lock. A different
    // selection, search or navigation supersedes the pending destination.
    if (openingResult.value === result) return
    openingResult.value = result
    try {
      const guid = await resolveMediaSelection(result)
      if (guid && openingResult.value === result) await router.push('/media/' + guid)
    } catch (error) {
      if (openingResult.value !== result) return
      const artist = result.music_type === 'artist' && error.response?.status !== 403
      notifyError(
        artist ? 'searchResultsPage.artistUnavailable' : 'searchResultsPage.importFailed',
        error,
      )
    } finally {
      if (openingResult.value === result) openingResult.value = null
    }
  }

  function setupImportListener() {
    wsHandler = (event, data) => {
      if (event !== 'media_imported' || !data?.guid) return
      const type = data.media_type?.toLowerCase()
      const index = searchResults.value.findIndex(
        (result) =>
          result.type === type &&
          ((data.tmdb_id && result.tmdb_id === data.tmdb_id) ||
            (data.igdb_id && result.igdb_id === data.igdb_id)),
      )
      if (index >= 0) {
        const updated = [...searchResults.value]
        updated[index] = { ...updated[index], in_library: true, id: data.guid }
        searchResults.value = updated
      }
    }
    subscribe('search', 'imports', wsHandler)
  }

  onMounted(setupImportListener)

  onUnmounted(() => {
    openingResult.value = null
    if (wsHandler) {
      unsubscribe('search', 'imports', wsHandler)
      wsHandler = null
    }
    if (searchAbortController) {
      searchAbortController.abort()
      searchAbortController = null
    }
  })

  return {
    // state
    openingResult,
    searchResults,
    listResults,
    totalResults,
    searchSource,
    incompleteTypes,
    loadingCatalog,
    cancelSearch,
    loading,
    loadingMore,
    hasMore,
    typeCounts,
    snapshot,
    resume,
    // actions
    performSearch,
    retrySearch: () => performSearch(lastSearch.query, lastSearch.filters),
    loadMore,
    navigateToResult,
  }
}
