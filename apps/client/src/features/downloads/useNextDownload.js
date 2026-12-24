import { ref, watch } from 'vue'
import { episodeNeighbours } from 'src/features/playback/useEpisodeNavigation'
import { offlineScope, offlineItem, forgetDownload } from 'src/features/downloads/offlineLibrary'
import { removeNativeDownload } from 'src/platform/nativeOffline'
import { useOfflineStore } from 'src/features/downloads/offline'
import { isAndroidApp } from 'src/platform/runtime'
import { useOfflineDownload } from './useOfflineDownload'

export function prefetchEnabled(scope) {
  return !!scope && localStorage.getItem(scope + ':next-wifi') === '1'
}

export function downloadOptions(owner) {
  const count = Number(localStorage.getItem(owner + ':next-count'))
  const gb = Number(localStorage.getItem(owner + ':next-gb'))
  return {
    count: [1, 2, 3, 5].includes(count) ? count : 1,
    gb: [2, 5, 10, 20, 50].includes(gb) ? gb : 10,
    cleanup: localStorage.getItem(owner + ':next-cleanup') === '1',
  }
}

export function useNextDownload(next, status, current) {
  const noop = () => {}
  if (!isAndroidApp()) return noop
  const owner = offlineScope()
  if (!prefetchEnabled(owner)) return noop
  const options = downloadOptions(owner)
  const active = () => offlineScope() === owner && prefetchEnabled(owner)
  const target = ref(null)
  const download = useOfflineDownload(target, { wifiOnly: true, limitGB: options.gb })
  let batch
  watch(
    [() => next.value?.guid, status, current],
    ([id, state, playing], _, cleanup) => {
      target.value = null
      batch = null
      if (!id || id === playing || !['native-streaming', 'streamable'].includes(state)) return
      const timer = setTimeout(() => {
        if (!active()) return
        batch = new Set([playing, id])
        target.value = id
      }, 15000)
      cleanup(() => {
        clearTimeout(timer)
        batch = null
      })
    },
    { immediate: true },
  )
  watch([target, download.allowed], ([, allowed]) => {
    if (allowed && target.value && active()) void download.start()
  })
  // Advance only after a complete local copy, including manually saved episodes.
  watch(download.status, async (status) => {
    const run = batch
    if (status !== 'ready' || !run || run.size > options.count || !active()) return
    try {
      const data = await episodeNeighbours(target.value)
      const id = data?.next_episode?.guid
      if (run !== batch || !id || run.has(id) || !active()) return
      run.add(id)
      target.value = id
    } catch {
      /* Leave completed copies usable when the network disappears. */
    }
  })
  return async (id) => {
    if (!active() || !downloadOptions(owner).cleanup) return
    const item = offlineItem(id)
    if (!item?.automatic || item.type !== 'episode') return
    try {
      await removeNativeDownload(item.key)
      if (!active() || offlineItem(id)?.key !== item.key) return
      forgetDownload(id)
      if (navigator.onLine) await useOfflineStore().updateOfflineItem(id, { status: 'removed' })
    } catch {
      /* Reconcile offline state when Downloads opens again. */
    }
  }
}
