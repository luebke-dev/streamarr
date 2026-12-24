import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { api } from 'src/shared/api/client'
import { useAuthStore } from 'src/shared/session/auth'
import { getConfiguredServerUrl } from 'src/platform/authStorage'
import { localMediaGuid, isMediaGuid } from 'src/shared/utils/posterUrls'

// Collect intersections across rows in one request. Never store viewing history in artwork.
const pending = new Set()
let timer
function enqueue(reader) {
  pending.add(reader)
  timer ??= setTimeout(flush, 24)
}
function flush() {
  timer = null
  const groups = new Map()
  for (const reader of pending) {
    if (!reader.current()) continue
    if (!groups.has(reader.id)) groups.set(reader.id, [])
    groups.get(reader.id).push(reader)
  }
  pending.clear()
  const ids = [...groups.keys()]
  for (let i = 0; i < ids.length; i += 64) {
    const batch = ids.slice(i, i + 64)
    api
      .post('/api/overlays/badges', batch)
      .then(({ data }) => {
        for (const id of batch) {
          for (const reader of groups.get(id)) {
            if (reader.current()) reader.update(data[id] || null)
          }
        }
      })
      .catch(() => {}) // Keep the basic poster available offline.
  }
}

export function usePosterBadges(card, media) {
  const badges = ref(null)
  const visible = ref(false)
  let observer
  onMounted(() => {
    if (!window.IntersectionObserver || !card.value?.$el) return
    const auth = useAuthStore()
    observer = new IntersectionObserver(([entry]) => {
      visible.value = entry.isIntersecting
    })
    observer.observe(card.value.$el)
    watch(
      [() => auth.user?.guid, getConfiguredServerUrl, () => localMediaGuid(media())],
      ([user, server, guid], _, cleanup) => {
        badges.value = null
        if (!user || !isMediaGuid(guid)) return
        let active = true
        const reader = {
          id: guid.toLowerCase(),
          current: () =>
            active &&
            visible.value &&
            !document.hidden &&
            user === auth.user?.guid &&
            getConfiguredServerUrl() === server,
          update: (data) => {
            badges.value = data
          },
        }
        const refresh = () => {
          if (reader.current()) enqueue(reader)
        }
        const stop = watch(visible, refresh, { immediate: true })
        document.addEventListener('visibilitychange', refresh)
        cleanup(() => {
          active = false
          pending.delete(reader)
          stop()
          document.removeEventListener('visibilitychange', refresh)
        })
      },
      { immediate: true },
    )
  })
  onBeforeUnmount(() => observer?.disconnect())
  return badges
}
