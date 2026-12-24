import { watch } from 'vue'
import { gameNotice, inbox } from './inbox'
import { getServerUrl } from 'src/platform/authStorage'
import { nativeNotice } from 'src/platform/notifications'
import { logger } from 'src/shared/utils/logger'

function reviewTopic(detail) {
  try {
    const topic = JSON.parse(detail.extra_data || 'null')?.review
    return ['requests', 'issues', 'admin_requests', 'admin_issues'].includes(topic) ? topic : null
  } catch {
    return null
  }
}

// WebSocket events also fire on reads and deletes. Remember only the most recent
// delivery cursor for this account, never the subject or message text.
export function watchNativeInbox(auth, ws) {
  return watch(
    () => auth.initialized && auth.isLoggedIn && auth.user?.guid,
    (owner, _, cleanup) => {
      if (!owner) return
      const server = getServerUrl()
      const key = 'streamarr.inbox.' + server + '/' + owner
      const current = () =>
        !stopped && auth.isLoggedIn && auth.user?.guid === owner && getServerUrl() === server
      let stopped = false
      let busy = false
      let again = false
      let timer
      let cursor
      try {
        cursor = JSON.parse(localStorage.getItem(key))
      } catch {
        // Private storage can be unavailable.
      }
      function save(time, ids) {
        cursor = { time, ids }
        try {
          localStorage.setItem(key, JSON.stringify(cursor))
        } catch {
          // In-memory deduplication still works.
        }
      }
      async function refresh() {
        if (!current()) return
        if (busy) {
          again = true
          return
        }
        busy = true
        try {
          const rows = await inbox.list(25)
          if (!current()) return
          // Do not announce the entire pre-existing archive on first login.
          const ordered = rows
            .filter((row) => row.created_at)
            .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
          if (!cursor) {
            const time = Date.parse(ordered.at(-1)?.created_at) || 0
            save(
              time,
              ordered.filter((row) => Date.parse(row.created_at) === time).map((row) => row.guid),
            )
            return
          }
          for (const row of ordered) {
            const time = Date.parse(row.created_at)
            if (
              !Number.isFinite(time) ||
              time < cursor.time ||
              (time === cursor.time && cursor.ids.includes(row.guid))
            )
              continue
            if (!row.read_at) {
              const detail = await inbox.detail(row.guid)
              if (!current()) return
              // GameSessions and the desktop game watcher already handle idle alerts.
              if (!detail.read_at && !gameNotice(detail, [])) {
                const topic = reviewTopic(detail)
                if (!topic?.startsWith('admin_') || auth.isSuperuser) {
                  await nativeNotice(detail.subject, detail.message, { id: row.guid, topic, owner })
                }
                if (!current()) return
              }
            }
            save(time, time === cursor.time ? [...cursor.ids, row.guid] : [row.guid])
          }
        } catch {
          if (current()) logger.warn('Native inbox refresh unavailable')
        } finally {
          busy = false
          if (again && current()) {
            again = false
            schedule()
          }
        }
      }
      function schedule() {
        clearTimeout(timer)
        timer = setTimeout(refresh, 200)
      }
      ws.onGlobalEvent('inbox_changed', schedule)
      ws.onReconnected(schedule)
      window.addEventListener('focus', schedule)
      cleanup(() => {
        stopped = true
        clearTimeout(timer)
        ws.offGlobalEvent('inbox_changed', schedule)
        ws.offReconnected(schedule)
        window.removeEventListener('focus', schedule)
      })
      void refresh()
    },
    { immediate: true, flush: 'sync' },
  )
}
