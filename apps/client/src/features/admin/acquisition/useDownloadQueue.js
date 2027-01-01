import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { usePagedRows } from 'src/shared/composables/usePagedRows'
import {
  getDownloadPage,
  pauseDownloadQueue,
  resumeDownloadQueue,
  setDownloadPaused,
  retrySubmission,
  deleteDownload,
} from './acquisitionAdminService'
import { downloadRows } from './downloadRows'

function controlError(key, response) {
  if (key === 'delete') return 'adminDownloads.deleteError'
  if (response?.status !== 409) return 'adminDownloaders.activity.controlFailed'
  if (response.data?.detail?.code === 'download_finished') return 'adminDownloads.alreadyFinished'
  return 'adminDownloaders.activity.storage'
}

export function useDownloadQueue() {
  const overview = shallowRef(null)
  const updates = shallowRef([])
  const groups = shallowRef({})
  const filter = ref('all')
  const error = ref('')
  const busy = ref(null)
  let nextHistoryRead = 0
  let query = { order_by: 'rank', order_desc: false }

  async function fetchPage(sort, page, perPage, signal, poll) {
    const revision = poll && Date.now() < nextHistoryRead && overview.value?.revision
    const params = { ...sort, page, per_page: perPage, group: filter.value }
    if (revision) params.known_revision = revision
    try {
      const data = await getDownloadPage(params, signal)
      if (signal.aborted) return null
      if (page === 1) {
        overview.value = data.overview
        updates.value = data.updates ?? []
        if (data.updates) return null
        groups.value = data.groups
        nextHistoryRead = Date.now() + 30000
      }
      return data
    } catch (reason) {
      if (!signal.aborted) overview.value = null
      throw reason
    }
  }

  const {
    rows: history,
    loading,
    error: stale,
    search: reload,
    refresh,
    load,
    more,
  } = usePagedRows(fetchPage, {
    initialSort: 'rank',
    interval: 5000,
    enabled: () => !busy.value,
  })
  const rows = computed(() => downloadRows(history.value, updates.value))

  let selecting
  function cancelSelection() {
    selecting?.abort()
    selecting = null
  }
  onScopeDispose(cancelSelection)

  function search(next) {
    cancelSelection()
    query = next
    reload(query)
  }

  function selectGroup(group) {
    if (filter.value === group) return
    filter.value = group
    search(query)
  }

  // Fetch the remaining failed IDs only on explicit bulk selection. A confirmation
  // must neither clear a newly failed job nor remove a job resumed in the meantime.
  async function failedIds(signal) {
    const ids = new Set()
    const params = { ...query, group: 'failed', per_page: 100 }
    for (let page = 1; ; page++) {
      const { items, total } = await getDownloadPage({ ...params, page }, signal)
      if (signal?.aborted) return new Set()
      for (const item of items) ids.add(item.guid)
      if (!items.length || page * params.per_page >= total) return ids
    }
  }

  async function failedSelection() {
    cancelSelection()
    const request = new AbortController()
    selecting = request
    try {
      return [...(await failedIds(request.signal))]
    } catch {
      if (!request.signal.aborted) error.value = 'adminDownloads.loadError'
      return []
    } finally {
      if (selecting === request) selecting = null
    }
  }

  async function change(key, run, errorLabel) {
    if (busy.value) return
    busy.value = key
    error.value = ''
    try {
      await run()
    } catch (e) {
      error.value = errorLabel ?? controlError(key, e.response)
    } finally {
      await refresh()
      busy.value = null
    }
  }

  function toggleQueue() {
    if (overview.value?.paused == null) return
    const send = overview.value.paused ? resumeDownloadQueue : pauseDownloadQueue
    return change('queue', async () => {
      const result = await send()
      if (result.downloaders.some((entry) => !entry.ok))
        error.value = 'adminDownloads.queue.partial'
    })
  }
  function toggle(row) {
    if (row.can_retry_submission) {
      return change(
        row.guid,
        () => retrySubmission(row.guid),
        'adminDownloads.submission.retryFailed',
      )
    }
    return change(row.guid, () => setDownloadPaused(row.guid, row.status !== 'paused'))
  }
  function remove(guids, failedOnly) {
    return change('delete', async () => {
      const eligible = failedOnly ? await failedIds() : null
      for (const guid of guids) {
        if (!eligible || eligible.has(guid)) await deleteDownload(guid)
      }
    })
  }

  return {
    overview,
    loading,
    stale,
    busy,
    error,
    rows,
    groups,
    filter,
    selectGroup,
    search,
    more,
    load,
    toggle,
    toggleQueue,
    remove,
    failedSelection,
    cancelSelection,
  }
}
