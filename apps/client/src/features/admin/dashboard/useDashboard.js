import { usePlaybackEvents } from 'src/features/admin/sessions/usePlaybackEvents'
import { computed, reactive, ref } from 'vue'
import {
  getDashboardSummary,
  getDownloadOverview,
  getOnlineUsers,
} from 'src/features/admin/acquisition/acquisitionAdminService'
import { getActivePlaybacks, getSystemMonitor } from 'src/features/admin/system/systemAdminService'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { logger } from 'src/shared/utils/logger'
import { libraryColor } from 'src/shared/utils/libraryColors'
import { presentDownload } from './downloadStatus'

const categories = [
  { type: 'MOVIES', key: 'movies', path: 'movies', icon: 'movie-outline' },
  { type: 'SHOWS', key: 'shows', path: 'shows', icon: 'television' },
  { type: 'GAMES', key: 'games', path: 'games', icon: 'gamepad-variant-outline' },
  { type: 'SONGS', key: 'tracks', path: 'music', icon: 'music-note-outline' },
  {
    type: 'BOOKS',
    key: 'books',
    path: 'books',
    icon: 'book-open-page-variant-outline',
  },
]

const sources = {
  summary: getDashboardSummary,
  queue: () => getDownloadOverview(),
  sessions: getActivePlaybacks,
  resources: () => getSystemMonitor({ latest: true }),
  online: getOnlineUsers,
}

export function useDashboard() {
  const data = reactive({})
  const indexedTotal = computed(() => {
    const sizes = data.summary?.catalog_bytes ?? data.summary?.indexed_bytes
    return sizes ? Object.values(sizes).reduce((sum, size) => sum + size, 0) : null
  })
  const catalog = computed(() => {
    const counts = data.summary?.catalog
    const present = data.summary?.catalog_with_files
    const sizes = data.summary?.catalog_bytes ?? data.summary?.indexed_bytes
    const rows = categories.map((item) => {
      // Older servers report episode bytes separately and have no file coverage counts.
      const nested =
        !data.summary?.catalog_bytes && item.type === 'SHOWS'
          ? (sizes?.EPISODES ?? 0) + (sizes?.SEASONS ?? 0)
          : 0
      return {
        ...item,
        color: libraryColor(item.path),
        games: item.type === 'GAMES' ? data.summary?.available_games : undefined,
        count: counts ? (counts[item.type] ?? 0) : null,
        withFiles: present ? (present[item.type] ?? 0) : null,
        size: sizes ? (sizes[item.type] ?? 0) + nested : null,
      }
    })
    if (indexedTotal.value != null) {
      const rest = indexedTotal.value - rows.reduce((sum, row) => sum + row.size, 0)
      if (rest > 0) {
        rows.push({ key: 'other', icon: 'file-outline', color: '#8997ac', size: rest, count: null })
      }
    }
    return rows
  })
  const errors = reactive({})
  const busy = ref(false)
  const pending = new Map()
  const failures = computed(() => Object.keys(errors).filter((key) => errors[key]))
  const jobs = computed(() =>
    (data.queue?.jobs || [])
      .filter((job) => ['downloading', 'in_progress'].includes(String(job.status).toLowerCase()))
      .map(presentDownload),
  )
  const offline = computed(
    () => data.queue?.downloaders?.filter((d) => d.error || !d.reachable) || [],
  )

  function load(key) {
    if (!pending.has(key)) {
      const request = Promise.resolve()
        .then(sources[key])
        .then((result) => {
          data[key] = result
          errors[key] = false
        })
        .catch((error) => {
          if (key === 'sessions' || key === 'queue' || key === 'resources') delete data[key]
          errors[key] = true
          logger.warn('Admin dashboard request failed', key, error)
        })
        .finally(() => pending.delete(key))
      pending.set(key, request)
    }
    return pending.get(key)
  }

  async function refresh() {
    if (busy.value) return
    busy.value = true
    try {
      await Promise.all(Object.keys(sources).map(load))
    } finally {
      busy.value = false
    }
  }

  const connected = usePlaybackEvents(async () => {
    await pending.get('sessions')
    await load('sessions')
  })
  let tick = 0
  function poll() {
    load('queue')
    tick++
    if (!connected.value || tick % 3 === 0) load('sessions')
    if (tick % 3 === 0) {
      load('online')
      load('resources')
    }
    if (tick % 12 === 0) load('summary')
  }
  // Refresh all panels when returning to the dashboard. Each source shares
  // its own pending request, so a slow query never blocks the faster panels.
  usePageRefresh(poll, 5000, {
    immediate: true,
    onShow: () => {
      void refresh()
    },
  })
  return {
    data,
    catalog,
    indexedTotal,
    errors,
    failures,
    busy,
    refresh,
    jobs,
    offline,
  }
}
