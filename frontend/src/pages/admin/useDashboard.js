import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import {
  getDashboardSummary,
  getDownloadOverview,
  getOnlineUsers,
  listDownloads,
  listSessions,
  pauseDownloadQueue,
  resumeDownloadQueue,
} from 'src/services/acquisitionAdminService'
import { listAdminGames } from 'src/services/lightraysService'
import { logger } from 'src/utils/logger'

const sources = {
  summary: getDashboardSummary,
  queue: () => getDownloadOverview(5),
  sessions: listSessions,
  games: listAdminGames,
  online: getOnlineUsers,
  recent: () => listDownloads(5),
}

export function useDashboard() {
  const data = reactive({})
  const errors = reactive({})
  const busy = ref(false)
  const changing = ref(false)
  const controlFailed = ref(false)
  const pending = new Map()
  const failures = computed(() => Object.keys(errors).filter((key) => errors[key]))
  const jobs = computed(() => data.queue?.jobs || [])
  const counts = computed(() => data.queue?.counts)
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

  async function toggleQueue() {
    if (changing.value || errors.queue || typeof data.queue?.paused !== 'boolean') return
    changing.value = true
    try {
      const result = await (data.queue.paused ? resumeDownloadQueue() : pauseDownloadQueue())
      controlFailed.value = !result?.downloaders?.length || result.downloaders.some((d) => !d.ok)
    } catch (error) {
      controlFailed.value = true
      logger.warn('Queue control failed', error)
    } finally {
      // A poll started before the action must not overwrite the new state.
      await pending.get('queue')
      await load('queue')
      changing.value = false
    }
  }

  let timer
  let tick = 0
  function poll() {
    if (document.hidden) return
    if (!changing.value) load('queue')
    load('games')
    tick++
    if (tick % 3 === 0) {
      load('online')
      load('sessions')
      load('recent')
    }
    if (tick % 12 === 0) load('summary')
  }
  const visible = () => {
    if (!document.hidden) refresh()
  }
  onMounted(() => {
    refresh()
    timer = setInterval(poll, 5000)
    document.addEventListener('visibilitychange', visible)
  })
  onUnmounted(() => {
    clearInterval(timer)
    document.removeEventListener('visibilitychange', visible)
  })
  return {
    data,
    errors,
    failures,
    busy,
    refresh,
    changing,
    controlFailed,
    toggleQueue,
    counts,
    jobs,
    offline,
  }
}
