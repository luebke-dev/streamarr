import { computed, ref, shallowRef } from 'vue'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import {
  getDownloadOverview,
  listDownloads,
  pauseDownloadQueue,
  resumeDownloadQueue,
  setDownloadPaused,
  retrySubmission,
  deleteDownload,
} from './acquisitionAdminService'
import { downloadRows, queueChanged } from './downloadRows'

function controlError(key, response) {
  if (key === 'delete') return 'adminDownloads.deleteError'
  if (response?.status !== 409) return 'adminDownloaders.activity.controlFailed'
  if (response.data?.detail?.code === 'download_finished') return 'adminDownloads.alreadyFinished'
  return 'adminDownloaders.activity.storage'
}

export function useDownloadQueue() {
  const overview = shallowRef(null)
  const history = shallowRef([])
  const loading = ref(true)
  const stale = ref(false)
  const error = ref('')
  const busy = ref(null)
  const rows = computed(() => downloadRows(history.value, overview.value?.jobs ?? []))
  let revision = 0
  let nextHistoryRead = 0

  async function refresh(force = false) {
    const current = ++revision
    const snapshot = getDownloadOverview()
    // Load both in parallel on a full refresh. Between polls, a changed set of
    // jobs can mean extraction just finished or a new transfer took its place.
    const entries =
      force || nextHistoryRead <= Date.now()
        ? listDownloads()
        : snapshot.then((next) =>
            current === revision && queueChanged(overview.value?.jobs, next.jobs ?? [])
              ? listDownloads()
              : null,
          )
    const [live, list] = await Promise.allSettled([snapshot, entries])
    if (revision !== current) return
    overview.value = live.status === 'fulfilled' ? live.value : null
    if (list.status === 'fulfilled' && list.value) {
      history.value = list.value
      nextHistoryRead = Date.now() + 30000
    }
    if (list.status === 'rejected') nextHistoryRead = 0
    stale.value = !overview.value || list.status === 'rejected'
    loading.value = false
  }

  usePageRefresh(() => refresh(), 5000, {
    immediate: true,
    onShow: () => refresh(true),
    enabled: () => !busy.value,
  })

  async function change(key, run, errorLabel) {
    if (busy.value) return
    ++revision
    busy.value = key
    error.value = ''
    try {
      await run()
    } catch (e) {
      error.value = errorLabel ?? controlError(key, e.response)
    } finally {
      nextHistoryRead = 0
      await refresh(true)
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
  function remove(guids) {
    return change('delete', async () => {
      for (const guid of guids) await deleteDownload(guid)
    })
  }

  return { overview, loading, stale, busy, error, rows, toggle, toggleQueue, remove }
}
