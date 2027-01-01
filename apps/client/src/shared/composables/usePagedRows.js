import { ref } from 'vue'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'

// Shared by card lists across the account and administration pages. Reload only the visible page range,
// cancel obsolete searches and deduplicate rows across page boundaries.
// fetchPage resolves to { items, total? } or null on an unchanged poll. Endpoints without a count
// may omit total, in which case a partial page marks the end.
export function usePagedRows(
  fetchPage,
  { initialSort = 'created_at', pageSize = 24, interval = 60000, enabled } = {},
) {
  const rows = ref([])
  const loading = ref(false)
  const more = ref(false)
  const error = ref(false)
  let query = {
    order_by: initialSort,
    order_desc: initialSort === 'created_at',
  }
  let pages = 0
  let pending
  function stop() {
    pending?.abort()
    pending = null
    loading.value = false
  }
  function search(next) {
    stop()
    query = next
    rows.value = []
    pages = 0
    more.value = false
    error.value = false
    void load()
  }

  async function load(append = false, poll = false) {
    if (!visible() || loading.value || (append && !more.value)) return
    const request = new AbortController()
    pending = request
    loading.value = true
    const data = new Map(append ? rows.value.map((row) => [row.guid, row]) : [])
    // A background refresh must preserve the loaded range and viewport. Only
    // request pages that the administrator has reached.
    const end = append ? pages + 1 : Math.max(1, pages)
    try {
      for (let page = append ? pages + 1 : 1; page <= end; page++) {
        const checkUpdates = poll && !error.value && page === 1
        const dataPage = await fetchPage(query, page, pageSize, request.signal, checkUpdates)
        if (!dataPage || request.signal.aborted) return
        const { items, total } = dataPage
        const hasMore = total == null ? items.length === pageSize : page * pageSize < total
        for (const row of items) data.set(row.guid, row)
        if (hasMore && page < end) continue
        rows.value = [...data.values()]
        pages = page
        more.value = hasMore
        error.value = false
        break
      }
    } catch {
      if (!request.signal.aborted) error.value = true
    } finally {
      if (pending === request) {
        loading.value = false
        pending = null
      }
    }
  }

  function refresh() {
    stop()
    return load()
  }
  const { visible } = usePageRefresh(() => load(false, true), interval, {
    immediate: true,
    onShow: () => load(),
    enabled: () => !loading.value && (!enabled || enabled()),
    pause: stop,
  })
  return { rows, loading, error, more, load, refresh, search }
}
