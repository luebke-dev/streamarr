import { mergeSearchHits } from 'src/features/search/mergeSearchHits'
import { computed, ref, shallowRef, onMounted, onUnmounted } from 'vue'
import { getFilters } from './searchApi'
import { isMusicCategory, missingMusic, recoverMusic, searchWithPreview } from './musicSearch'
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

/**
 * Composable that owns the search-results data layer:
 *
 * - reactive results / list-results / loading / source state
 * - performSearch(query, filters) with AbortController-based cancellation
 * - navigateToResult(result) (handles in-library, get-or-import, push)
 * - loadFilterOptions() with option lists + name lookup state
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
  const searchResults = ref([])
  const listResults = ref([])
  const totalResults = ref(0)
  const searchSource = ref(null)
  const incompleteMusic = ref(false)
  const loadingMusic = ref(false)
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
    incompleteMusic,
    currentPage,
    totalPages,
    typeCounts,
  }
  function snapshot() {
    return Object.fromEntries(Object.entries(pagination).map(([key, state]) => [key, state.value]))
  }
  function resume(saved, query, filters) {
    searchAbortController?.abort()
    loadingMusic.value = false
    for (const [key, state] of Object.entries(pagination)) state.value = saved[key]
    lastSearch = { query, filters }
  }

  // Lookup tables / option lists
  const genreNames = ref({})
  const allGenreOptions = ref([])
  const genreOptions = ref([])
  const platformOptions = ref([])
  const personOptions = ref([])
  const allPersonOptions = ref([])
  const yearOptions = ref([])
  const allStudioOptions = ref([])
  const studioOptions = ref([])
  const containerOptions = ref([])
  const contentRatingOptions = ref([])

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
    loadingMusic.value = loadingMore.value = loading.value = false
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
    lastSearch = { query, filters }
    if (append) loadingMore.value = true
    else {
      incompleteMusic.value = false
      loading.value = true
    }
    try {
      // The search page keeps the URL-derived contract: string/array filters,
      // search_type always 'all', and the trimmed text query. Facets are opt-in
      // and drive the type tabs.
      const payload = buildSearchPayload(query, filters, {
        page,
        perPage: PER_PAGE,
        withFacets: true,
      })

      const response = await searchWithPreview(payload, signal, (local) => {
        preview = true
        searchResults.value = local.hits
        totalResults.value = local.total ?? local.hits.length
        currentPage.value = 1
        totalPages.value = 0
        listResults.value = local.list_hits || []
        typeCounts.value = {}
        searchSource.value = local.source || 'local'
        loading.value = false
        loadingMusic.value = true
      })
      const hits = response?.hits || []
      if (signal.aborted) return
      const keepLocal = preview && response?.partial && !(response.total_pages > 1)
      searchResults.value = mergeSearchHits(append || keepLocal ? searchResults.value : [], hits)
      totalResults.value = keepLocal ? searchResults.value.length : (response?.total ?? hits.length)
      currentPage.value = response?.page ?? page
      totalPages.value = response?.total_pages ?? 0
      searchSource.value = response?.source || null
      const missing = missingMusic(response)
      incompleteMusic.value = missing.length > 0
      loadingMusic.value = Boolean(
        missing.length &&
        payload.query &&
        !append &&
        totalPages.value <= 1 &&
        isMusicCategory(payload.media_type),
      )
      if (loadingMusic.value) {
        recoverMusic(payload, missing, signal, addMusic, (incomplete) => {
          loadingMusic.value = false
          incompleteMusic.value = incomplete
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

      // Lazy-load genre names if we filter by an unknown genre id.
      if (filters.genre_id && !genreNames.value[filters.genre_id]) {
        try {
          const filtersRes = await getFilters(signal)
          for (const g of filtersRes.genres || []) genreNames.value[g.id] = g.name
        } catch (err) {
          if (err.code !== 'ERR_CANCELED' && err.name !== 'CanceledError') {
            logger.warn('[Search] Genre lookup failed:', err)
          }
        }
      }
    } catch (error) {
      if (signal.aborted || error.code === 'ERR_CANCELED' || error.name === 'CanceledError') return
      if (preview) {
        loadingMusic.value = false
        incompleteMusic.value = true
        return
      }
      notifyError('searchResultsPage.searchFailed', error)
      // A failed "load more" keeps the results the user already has.
      if (!append) {
        searchResults.value = []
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

  async function loadFilterOptions() {
    try {
      const filters = await getFilters()
      const opts = (filters.genres || []).map((g) => ({ label: g.name, value: g.id }))
      allGenreOptions.value = opts
      genreOptions.value = opts
      for (const g of filters.genres || []) genreNames.value[g.id] = g.name
      platformOptions.value = (filters.platforms || []).map((p) => ({
        label: p.name,
        value: p.id,
      }))
      const persons = (filters.persons || []).map((person) => ({
        label: person.name,
        value: person.id,
      }))
      allPersonOptions.value = persons
      personOptions.value = persons
      yearOptions.value = (filters.years || []).map((year) => ({
        label: String(year),
        value: Number(year),
      }))
      const studios = (filters.studios || []).map((name) => ({ label: name, value: name }))
      allStudioOptions.value = studios
      studioOptions.value = studios
      containerOptions.value = (filters.containers || []).map((name) => ({
        label: name,
        value: name,
      }))
      contentRatingOptions.value = (filters.content_ratings || []).map((name) => ({
        label: name,
        value: name,
      }))
    } catch (err) {
      logger.warn('[Search] Filter option load failed:', err)
    }
  }

  /**
   * Local typeahead filter for the genre <q-select use-input>.
   */
  function filterGenreOptions(val, update) {
    update(() => {
      if (!val) {
        genreOptions.value = allGenreOptions.value
      } else {
        const needle = val.toLowerCase()
        genreOptions.value = allGenreOptions.value.filter((g) =>
          g.label.toLowerCase().includes(needle),
        )
      }
    })
  }

  function filterStudioOptions(val, update) {
    update(() => {
      if (!val) {
        studioOptions.value = allStudioOptions.value
      } else {
        const needle = val.toLowerCase()
        studioOptions.value = allStudioOptions.value.filter((studio) =>
          studio.label.toLowerCase().includes(needle),
        )
      }
    })
  }

  function filterPersonOptions(val, update) {
    update(() => {
      if (!val) {
        personOptions.value = allPersonOptions.value
      } else {
        const needle = val.toLowerCase()
        personOptions.value = allPersonOptions.value.filter((person) =>
          person.label.toLowerCase().includes(needle),
        )
      }
    })
  }

  function setupImportListener() {
    wsHandler = (event, data) => {
      if (event === 'media_imported' && data) {
        for (const result of searchResults.value) {
          const matches =
            (data.tmdb_id && result.tmdb_id === data.tmdb_id) ||
            (data.igdb_id && result.igdb_id === data.igdb_id)
          if (matches) {
            result.in_library = true
            result.id = data.guid
            logger.debug('[Search] Media imported via WebSocket:', data.title)
            break
          }
        }
      }
    }
    subscribe('search', 'imports', wsHandler)
  }

  onMounted(() => {
    loadFilterOptions()
    setupImportListener()
  })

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
    incompleteMusic,
    loadingMusic,
    cancelSearch,
    loading,
    loadingMore,
    hasMore,
    typeCounts,
    genreOptions,
    platformOptions,
    personOptions,
    yearOptions,
    studioOptions,
    containerOptions,
    contentRatingOptions,
    genreNames,
    snapshot,
    resume,
    // actions
    performSearch,
    retrySearch: () => performSearch(lastSearch.query, lastSearch.filters),
    loadMore,
    navigateToResult,
    filterGenreOptions,
    filterPersonOptions,
    filterStudioOptions,
  }
}
