import { nextTick, onScopeDispose, ref, watch } from 'vue'
import { debounce } from 'quasar'
import { libraryForType } from 'src/shared/composables/useMediaFormatters'
import { loadSearchPage } from './searchPage'

/** The header edits the URL. SearchResultsPage owns all result requests. */
export function useHeaderSearch(router) {
  const searchMode = ref(false)
  const searchQuery = ref('')
  const searchInputRef = ref(null)
  const delayedSubmit = debounce(submitSearch, 200)
  const delayedMusic = debounce(submitSearch, 320)

  function prepareSearch() {
    // Let navigation handle a failed chunk load, e.g. after a network change.
    if (router.currentRoute.value.path !== '/search') void loadSearchPage().catch(() => {})
  }

  function cancelPending() {
    delayedSubmit.cancel()
    delayedMusic.cancel()
  }

  function currentQuery() {
    const { path, query } = router.currentRoute.value
    return path === '/search' && typeof query.q === 'string' ? query.q : ''
  }

  function openSearch() {
    if (!searchMode.value) {
      prepareSearch()
      searchQuery.value = currentQuery()
      searchMode.value = true
    }
    nextTick(() => searchInputRef.value?.focus())
  }

  function closeSearch() {
    cancelPending()
    searchMode.value = false
    searchQuery.value = ''
  }

  function updateSearch(value) {
    cancelPending()
    searchQuery.value = value
    if (value.trim().length < 2) submitSearch()
    else if (libraryForType(router.currentRoute.value.query.media_type) === 'MUSIC') delayedMusic()
    else delayedSubmit()
  }

  function submitSearch() {
    cancelPending()
    if (!searchMode.value) return
    return navigate(searchQuery.value)
  }

  function controllerSearch() {
    prepareSearch()
    const query = searchMode.value ? searchQuery.value : currentQuery()
    closeSearch()
    return { query, submit: navigate }
  }

  function navigate(value) {
    const term = value.trim()
    const { path, query } = router.currentRoute.value
    if (path !== '/search') {
      if (term.length >= 2) return router.push({ path: '/search', query: { q: term } })
      return
    }
    // Keep filters and a single history entry while refining the same search.
    const q = term.length >= 2 ? term : undefined
    if (q !== query.q) return router.replace({ query: { ...query, q } })
  }

  watch(
    () => router.currentRoute.value.path,
    (path) => {
      if (path !== '/search') closeSearch()
    },
  )
  onScopeDispose(cancelPending)

  return {
    searchMode,
    searchQuery,
    searchInputRef,
    openSearch,
    closeSearch,
    updateSearch,
    submitSearch,
    controllerSearch,
  }
}
