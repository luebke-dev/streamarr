import { nativePlugin } from 'src/platform/android/plugin'
import { ref, watch } from 'vue'
import { nativeNotice } from 'src/platform/notifications'
import { Notify } from 'quasar'
import { api } from 'src/shared/api/client'
import { getServerUrl } from 'src/platform/authStorage'
import { notificationLink } from 'src/shared/api/linkRouting'
import { logger } from 'src/shared/utils/logger'

import { gameSample } from 'src/features/playback/progress/playbackSample'

export const localGameSession = ref('')

export async function gameLaunchers() {
  return (await api.get('/api/coordinator/launchers')).data
}

export function gameRoute(session, mode = 'join') {
  return {
    path: '/play/' + encodeURIComponent(session.media_id),
    query: {
      type: 'game',
      session: session.session_id,
      mode,
      ...([2, 3, 4].includes(session.local_pads) ? { pads: String(session.local_pads) } : {}),
    },
  }
}

export function endOwnGame(sessionId) {
  return api.post('/api/coordinator/sessions/stop', { session_id: sessionId })
}

export async function activeGames(previews = true) {
  const params = previews ? { previews, live_preview: true } : { previews }
  const { data } = await api.get('/api/coordinator/sessions', { params })
  return data
}

// Guests do not use an owner's two device slots but keep the session live.
export function isParkedGame(session) {
  return session?.parked ?? session?.devices === 0
}

// The server enforces the limit when issuing a join ticket. Existing
// devices can still reconnect with their own resume ticket.
export function canJoinGame(session) {
  return Number.isInteger(session?.devices) && session.devices >= 0 && session.devices < 2
}

// Revalidate notification actions against the current session, not the
// device count from the time the notification was posted.
function notificationRoute(row, mode) {
  if (localGameSession.value || !canJoinGame(row)) return
  if (mode !== 'join' && mode !== 'takeover') return
  return gameRoute(row, row.devices ? mode : 'join')
}

export async function ownGame(id) {
  return (await activeGames(false)).find((session) => session.session_id === id)
}

export function mergeLiveGames(history, sessions) {
  const active = new Set(sessions.map((s) => s.media_id))
  const id = (item) => item.media_item?.guid || item.game_guid || item.movie_guid
  const games = sessions.map((session) => {
    const previous = history.find((item) => id(item) === session.media_id)
    return {
      guid: 'live-' + session.session_id,
      content_type: 'game',
      media_item: {
        ...previous?.media_item,
        guid: session.media_id,
        media_type: 'GAMES',
        year: session.year ?? previous?.media_item?.year,
        title: previous?.media_item?.title || session.title,
      },
      live: session,
    }
  })
  return [...games, ...history.filter((item) => !active.has(id(item)))]
}

export function watchAndroidGames(router, auth, t) {
  const player = nativePlugin()
  if (!player) return
  const owner = () => (auth.isLoggedIn ? auth.user?.guid || '' : '')
  const sync = () => {
    const server = getServerUrl().replace(/\/+$/, '')
    const games = auth.gamingEnabled !== false
    return player
      .watchGames(
        owner() && server && auth.accessToken
          ? {
              url: server + '/api/coordinator/sessions',
              linkUrl: notificationLink(owner()),
              token: auth.accessToken,
              owner: owner(),
              local: localGameSession.value,
              localDevice: auth.deviceId,
              games,
              gamePush: games,
              mediaPush: true,
              admin: Boolean(auth.isSuperuser),
              push: true,
            }
          : {},
      )
      .catch(() => logger.warn('Game notifications unavailable'))
  }
  async function act({ owner: user, session_id: sid, mode, topic }) {
    if (!user || owner() !== user || mode === 'open') return
    try {
      await router.isReady()
      if (owner() !== user) return
      if (mode === 'inbox') {
        if (topic === 'requests' || topic === 'issues') await router.push('/' + topic)
        if (auth.isSuperuser && (topic === 'admin_requests' || topic === 'admin_issues'))
          await router.push('/admin/' + topic.slice(6))
        return
      }
      if (mode === 'review-device') {
        await router.push({ path: '/settings', query: { section: 'devices', device: sid } })
        return
      }
      const row = await ownGame(sid)
      if (!row || owner() !== user) return
      if (mode === 'stop') {
        await endOwnGame(sid)
        // Coordinator sends detached to every live socket. That event also
        // leaves this player, so do not pop the route a second time here.
      } else {
        const route = notificationRoute(row, mode)
        if (route) await router.push(route)
      }
    } catch {
      Notify.create({
        type: 'negative',
        message: topic ? t('inbox.error') : t('playPage.gameSessionUnavailable'),
      })
    } finally {
      sync()
    }
  }
  let listening = false
  return watch(
    [
      () => auth.initialized,
      owner,
      () => auth.accessToken,
      () => auth.gamingEnabled,
      () => auth.isSuperuser,
      localGameSession,
      () => auth.deviceId,
      () => getServerUrl(),
      () => notificationLink(owner()),
    ],
    () => {
      if (!auth.initialized) return
      if (!listening) {
        listening = true
        player.addListener('gameSession', act)
        player.addListener('gameAccessExpired', ({ owner: user }) => {
          if (user && user === owner()) {
            auth.refreshAccessToken().catch(() => logger.warn('Game notification access expired'))
          }
        })
      }
      sync()
    },
    { immediate: true },
  )
}

export async function publishGameContext(sessionId, stats, media, device) {
  const resolution = stats?.resolution || ''
  const bounded = (value, max) => Math.min(max, Math.max(0, Math.round(Number(value) || 0)))
  const { data } = await api.post(
    '/api/coordinator/sessions/context',
    {
      session_id: sessionId,
      resolution: /^\d{1,5}[x×]\d{1,5}$/.test(resolution) ? resolution : '',
      telemetry: gameSample(stats),
      fps: bounded(stats?.fps, 1000),
      ping: bounded(stats?.rtt, 60000),
      loss: Math.min(100, Math.max(0, Number(stats?.loss) || 0)),
      codec: stats?.codec?.slice(0, 32) || null,
      mbps: Number.isFinite(Number(stats?.mbps))
        ? Math.min(10000, Math.max(0, Number(stats.mbps)))
        : null,
      media,
      device,
    },
    { timeout: 4000 },
  )
  return data
}

export const companionLifetime = 12

export function activeCompanion(context) {
  const media = context?.media
  const age = context?.media_age_seconds
  if (
    !media ||
    media.paused ||
    media.parked ||
    !Number.isFinite(age) ||
    age < 0 ||
    age > companionLifetime
  )
    return null
  return media
}

export async function companionForSession(id, takeover = false) {
  const context = (await ownGame(id))?.context
  const media = context?.media
  // Only bridge a recent playing heartbeat. A parked game can sit for hours.
  const age = context?.media_age_seconds
  if (!takeover || !activeCompanion(context)) return media
  return { ...media, position: media.position + age }
}

// Use the same owner-scoped rows and idle policy as Android, without fetching artwork.
export function watchDesktopGames(router, auth, reveal, t) {
  return watch(
    () => auth.initialized && auth.gamingEnabled !== false && auth.isLoggedIn && auth.user?.guid,
    (owner, _, cleanup) => {
      if (!owner) return
      let stopped = false
      let timer
      let seen = new Map()
      const notices = new Map()
      const unwatch = watch(
        localGameSession,
        (id) => {
          if (id) notices.get(id)?.()
        },
        { flush: 'sync' },
      )
      const current = () => !stopped && auth.isLoggedIn && auth.user?.guid === owner
      async function act(id, mode) {
        try {
          if (!current() || localGameSession.value) return
          const row = await ownGame(id)
          const route = notificationRoute(row, mode)
          if (!route || !current() || !(await reveal())) return
          if (current() && !localGameSession.value) await router.push(route)
        } catch {
          logger.warn('Game session unavailable')
        }
      }
      async function announce(row, idle) {
        const id = row.session_id
        const remote = () => current() && localGameSession.value !== id
        const title = row.title || 'Streamarr'
        const body = t(
          'viewingHistory.' + (idle ? 'idleGame' : isParkedGame(row) ? 'parkedGame' : 'remoteGame'),
          { minutes: row.inactivity_minutes },
        )
        if (!remote()) return
        const joinable = !localGameSession.value && canJoinGame(row)
        notices.get(id)?.()
        const cancel = () => notices.delete(id)
        notices.set(id, cancel)
        try {
          const mode = await nativeNotice(title, body, {
            join: joinable
              ? t(row.devices ? 'viewingHistory.joinGame' : 'viewingHistory.continuePlaying')
              : undefined,
            takeover: joinable && row.devices ? t('viewingHistory.takeOverGame') : undefined,
          })
          if (notices.get(id) !== cancel) return
          notices.delete(id)
          if (joinable && (mode === 'join' || (row.devices && mode === 'takeover')))
            await act(id, mode)
          return
        } catch {
          if (notices.get(id) !== cancel) return
          notices.delete(id)
          logger.warn('Desktop game notification unavailable')
        }
        if (!remote()) return
        const action = (label, mode) => ({
          label: t('viewingHistory.' + label),
          color: 'white',
          handler: () => act(row.session_id, mode),
        })
        notices.get(id)?.()
        const dismiss = Notify.create({
          group: false,
          onDismiss: () => {
            if (notices.get(id) === dismiss) notices.delete(id)
          },
          message: title,
          caption: body,
          icon: 'sports_esports',
          timeout: 9000,
          actions:
            localGameSession.value || !canJoinGame(row)
              ? []
              : row.devices
                ? [action('joinGame', 'join'), action('takeOverGame', 'takeover')]
                : [action('continuePlaying', 'join')],
        })
        notices.set(id, dismiss)
      }
      async function poll() {
        try {
          const rows = await activeGames(false)
          if (!current()) return
          const next = new Map()
          for (const row of rows) {
            const id = row.session_id
            const prior = seen.get(id)
            const local = id === localGameSession.value
            const idle =
              row.inactivity_minutes > 0 && row.input_idle_seconds >= 60 * row.inactivity_minutes
            const parked = isParkedGame(row)
            next.set(id, { idle, local, devices: row.devices, parked })
            if (local) continue
            if (
              !prior ||
              (idle && !prior.idle) ||
              (!prior.local && (row.devices !== prior.devices || parked !== prior.parked))
            )
              void announce(row, idle)
          }
          for (const [id, dismiss] of notices) {
            if (!next.has(id)) dismiss?.()
          }
          seen = next
        } catch {
          // A temporary outage must not replay old alerts on reconnect.
        } finally {
          if (current()) timer = setTimeout(poll, 15000)
        }
      }
      cleanup(() => {
        stopped = true
        unwatch()
        for (const dismiss of notices.values()) dismiss?.()
        clearTimeout(timer)
      })
      void poll()
    },
    { immediate: true },
  )
}
