import { computed, onMounted, ref, watch } from 'vue'
import { useIntersection } from 'quasar'
import { followGame } from 'src/features/gaming/sessions/gameFeed'
import { api } from 'src/shared/api/client'
import { useAuthStore } from 'src/shared/session/auth'
import { getConfiguredServerUrl } from 'src/platform/authStorage'
import { deviceCopy } from 'src/features/downloads/deviceDownloads'
import { offlineScope } from 'src/features/downloads/offlineLibrary'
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
  const batches = new Map()
  for (const reader of pending) {
    if (!reader.current()) continue
    if (!batches.has(reader.continueCard)) batches.set(reader.continueCard, new Map())
    const groups = batches.get(reader.continueCard)
    if (!groups.has(reader.id)) groups.set(reader.id, [])
    groups.get(reader.id).push(reader)
  }
  pending.clear()
  for (const [continueCard, groups] of batches) fetchBadges(groups, continueCard)
}

function fetchBadges(groups, continueCard) {
  const ids = [...groups.keys()]
  const params = new URLSearchParams()
  if (offlineScope()) params.set('include_parts', 'true')
  if (continueCard) params.set('continue_card', 'true')
  const path = '/api/overlays/badges' + (params.size ? '?' + params : '')
  for (let i = 0; i < ids.length; i += 64) {
    const batch = ids.slice(i, i + 64)
    api
      .post(path, batch)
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

export function usePosterBadges(card, media, continueCard = false) {
  const badges = ref(null)
  if (typeof IntersectionObserver === 'undefined') return badges
  const session = ref(null)
  const { isIntersecting: visible } = useIntersection({ target: card })
  onMounted(() => {
    if (!card.value?.$el) return
    const auth = useAuthStore()
    watch(
      [() => auth.user?.guid, getConfiguredServerUrl, () => localMediaGuid(media())],
      ([user, server, guid], _, cleanup) => {
        badges.value = null
        if (!user || !isMediaGuid(guid)) return
        let active = true
        const reader = {
          id: guid.toLowerCase(),
          continueCard,
          current: () =>
            active &&
            visible.value &&
            !document.hidden &&
            user === auth.user?.guid &&
            getConfiguredServerUrl() === server,
          update: (data) => {
            badges.value = data
            follow(data)
          },
        }
        let unfollow
        const follow = (data) => {
          const enabled =
            !continueCard &&
            auth.gamingEnabled !== false &&
            reader.current() &&
            (data?.show_play_time || data?.show_parking)
          if (enabled && !unfollow) {
            unfollow = followGame(user, reader.id, (row) => {
              session.value = row
            })
          } else if (!enabled && unfollow) {
            unfollow()
            unfollow = null
            session.value = null
          }
        }
        const refresh = () => {
          follow(badges.value)
          if (reader.current()) enqueue(reader)
        }
        const stop = watch(visible, refresh, { immediate: true })
        document.addEventListener('visibilitychange', refresh)
        cleanup(() => {
          active = false
          follow(null)
          pending.delete(reader)
          stop()
          document.removeEventListener('visibilitychange', refresh)
        })
      },
      { immediate: true },
    )
  })
  return computed(() => {
    const data =
      session.value && badges.value ? { ...badges.value, game: session.value } : badges.value
    // The API omits "local" when the library's availability overlay is disabled.
    if (typeof data?.local !== 'boolean') return data
    const guid = localMediaGuid(media())
    const device = isMediaGuid(guid) && deviceCopy(guid.toLowerCase(), data.part_count)
    return device ? { ...data, device } : data
  })
}
