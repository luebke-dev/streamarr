import { shallowRef, watch } from 'vue'
import { getConfiguredServerUrl } from 'src/platform/authStorage'
import { useAuthStore } from 'src/shared/session/auth'
import { activeGames } from './gameSessions'

// A row, detail page and many game posters can be visible together. Subscribe
// once per signed-in server, requesting snapshots only for visible previews.
export const ACTIVE_GAME_REFRESH_MS = 8500
const feeds = new Map()

function feedFor(user) {
  const key = JSON.stringify([getConfiguredServerUrl(), user])
  if (feeds.has(key)) return feeds.get(key)
  const readers = new Map()
  let rows = []
  let pending
  let timer
  const wantsImages = () => [...readers.values()].some(Boolean)
  const refresh = async () => {
    if (document.hidden || !readers.size) return
    const previews = wantsImages()
    if (pending && (pending.previews || !previews)) return pending.done
    const request = { previews }
    pending = request
    clearTimeout(timer)
    request.done = activeGames(previews)
      .then(
        (games) => {
          if (pending !== request) return
          rows = games
          for (const update of readers.keys()) update(rows)
        },
        () => {
          // A failed refresh is not proof the session ended. Keep the last
          // frame until the server confirms the current list.
        },
      )
      .finally(() => {
        if (pending !== request) return
        pending = null
        timer = setTimeout(refresh, rows.length ? ACTIVE_GAME_REFRESH_MS : 15000)
      })
    return request.done
  }
  const feed = {
    refresh,
    subscribe(update, previews) {
      const first = readers.size === 0
      const upgrade = previews && !wantsImages()
      readers.set(update, previews)
      update(rows)
      if (first) document.addEventListener('visibilitychange', refresh)
      if (first || upgrade) void refresh()
      return () => {
        readers.delete(update)
        if (readers.size) return
        document.removeEventListener('visibilitychange', refresh)
        clearTimeout(timer)
        pending = null
        feeds.delete(key)
      }
    },
  }
  feeds.set(key, feed)
  return feed
}

export function useGameFeed(mode) {
  const auth = useAuthStore()
  const sessions = shallowRef([])
  let feed
  watch(
    [() => auth.gamingEnabled !== false && auth.user?.guid, getConfiguredServerUrl, mode],
    ([user, , view], _, cleanup) => {
      sessions.value = []
      feed = null
      if (!user || !view) return
      feed = feedFor(user)
      cleanup(
        feed.subscribe((rows) => {
          sessions.value = rows
        }, view === 'previews'),
      )
    },
    { immediate: true },
  )
  return { sessions, refreshSessions: () => feed?.refresh() }
}

// Only ordinary posters ask for this. Continue has its exact session already.
export function followGame(user, guid, update) {
  return feedFor(user).subscribe((rows) => {
    update(rows.find((row) => row.media_id === guid))
  }, false)
}
