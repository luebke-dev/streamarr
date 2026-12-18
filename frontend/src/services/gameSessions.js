import { ref, watch } from 'vue'
import { Notify } from 'quasar'
import { api } from 'boot/axios'
import { getServerUrl, getConfiguredServerUrl } from 'src/utils/authStorage'
import { logger } from 'src/utils/logger'

export const localGameSession = ref('')
export const gamePushEnabled = ref(false)
let preference = ''
export const mediaPushEnabled = ref(false)
let mediaPreference = ''

export function setMediaPush(enabled) {
  mediaPushEnabled.value = enabled
  if (mediaPreference) localStorage.setItem(mediaPreference, enabled ? '1' : '0')
}

export function setGamePush(enabled) {
  gamePushEnabled.value = enabled
  if (preference) localStorage.setItem(preference, enabled ? '1' : '0')
}

export function gameRoute(session, mode = 'join') {
  return {
    path: '/play/' + encodeURIComponent(session.media_id),
    query: { type: 'game', session: session.session_id, mode },
  }
}

export function endOwnGame(sessionId) {
  return api.post('/api/lightrays/sessions/stop', { session_id: sessionId })
}

export async function activeGames(previews = true) {
  const params = previews ? { previews, live_preview: true } : { previews }
  const { data } = await api.get('/api/lightrays/sessions', { params })
  return data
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
        title: previous?.media_item?.title || session.title,
      },
      live: session,
    }
  })
  return [...games, ...history.filter((item) => !active.has(id(item)))]
}

export function watchAndroidGames(router, auth) {
  const player = window.Capacitor?.Plugins?.StreamarrPlayer
  if (!player) return
  const owner = () => (auth.isLoggedIn ? auth.user?.guid || '' : '')
  const sync = () => {
    const server = getServerUrl().replace(/\/+$/, '')
    return player
      .watchGames(
        owner() && server && auth.accessToken
          ? {
              url: server + '/api/lightrays/sessions',
              token: auth.accessToken,
              owner: owner(),
              local: localGameSession.value,
              localDevice: auth.deviceId,
              games: auth.gamingEnabled !== false,
              gamePush: auth.gamingEnabled !== false && gamePushEnabled.value,
              mediaPush: mediaPushEnabled.value,
              push: mediaPushEnabled.value || (auth.gamingEnabled !== false && gamePushEnabled.value),
            }
          : {},
      )
      .catch(() => logger.warn('Game notifications unavailable'))
  }
  async function act({ owner: user, session_id: sid, mode }) {
    if (!user || owner() !== user || mode === 'open') return
    try {
      await router.isReady()
      const { data } = await api.get('/api/lightrays/sessions')
      const row = data.find((s) => s.session_id === sid)
      if (!row || owner() !== user) return
      if (mode === 'stop') {
        await endOwnGame(sid)
        // Lightrays sends detached to every live socket. That event also
        // leaves this player, so do not pop the route a second time here.
      } else if (
        ['join', 'takeover'].includes(mode) &&
        localGameSession.value !== sid &&
        row.devices < 2
      ) {
        await router.push(gameRoute(row, mode))
      }
    } catch {
      Notify.create({
        type: 'negative',
        message: navigator.language.startsWith('de')
          ? 'Spielsitzung nicht erreichbar'
          : 'Game session unavailable',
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
      localGameSession,
      () => auth.deviceId,
      gamePushEnabled,
      mediaPushEnabled,
      () => getServerUrl(),
    ],
    () => {
      if (!auth.initialized) return
      const key = owner() ? JSON.stringify(['gamePush', getConfiguredServerUrl() || getServerUrl(), owner()]) : ''
      if (key !== preference) {
        preference = key
        mediaPreference = key ? JSON.stringify(['mediaPush', getConfiguredServerUrl() || getServerUrl(), owner()]) : ''
        const media = !!mediaPreference && localStorage.getItem(mediaPreference) === '1'
        const enabled = !!key && localStorage.getItem(key) === '1'
        if (gamePushEnabled.value !== enabled || mediaPushEnabled.value !== media) {
          mediaPushEnabled.value = media
          gamePushEnabled.value = enabled
          return
        }
      }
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
    '/api/lightrays/sessions/context',
    {
      session_id: sessionId,
      resolution: /^\d{1,5}[x×]\d{1,5}$/.test(resolution) ? resolution : '',
      fps: bounded(stats?.fps, 1000),
      ping: bounded(stats?.rtt, 60000),
      loss: Math.min(100, Math.max(0, Number(stats?.loss) || 0)),
      codec: stats?.codec?.slice(0, 32) || null,
      mbps: Number.isFinite(Number(stats?.mbps)) ? Math.min(10000, Math.max(0, Number(stats.mbps))) : null,
      media,
      device,
    },
    { timeout: 4000 },
  )
  return data
}

export async function companionForSession(id, takeover = false) {
  const { data } = await api.get('/api/lightrays/sessions')
  const context = data.find((row) => row.session_id === id)?.context
  const media = context?.media
  // Only bridge a recent playing heartbeat. A parked game can sit for hours.
  const age = context?.media_age_seconds
  if (!takeover || !media || media.paused || media.parked || !(age > 0 && age <= 12)) return media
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
      const sessions = async () => (await api.get('/api/lightrays/sessions')).data
      async function act(id, mode) {
        try {
          if (!current() || localGameSession.value) return
          const row = (await sessions()).find((s) => s.session_id === id)
          if (!row || row.devices >= 2 || !current() || !(await reveal())) return
          if (current() && !localGameSession.value)
            await router.push(gameRoute(row, row.devices ? mode : 'join'))
        } catch {
          logger.warn('Game session unavailable')
        }
      }
      async function announce(row, idle) {
        const id = row.session_id
        const remote = () => current() && localGameSession.value !== id
        const title = row.title || 'Streamarr'
        const body = t(
          'viewingHistory.' + (idle ? 'idleGame' : row.devices ? 'remoteGame' : 'parkedGame'),
          { minutes: row.inactivity_minutes },
        )
        if (!document.hasFocus()) {
          try {
            const { invoke } = await import('@tauri-apps/api/core')
            if (remote()) await invoke('notify_game_session', { title, body })
            return
          } catch {
            logger.warn('Desktop game notification unavailable')
          }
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
            localGameSession.value || row.devices >= 2
              ? []
              : row.devices
                ? [action('joinGame', 'join'), action('takeOverGame', 'takeover')]
                : [action('continuePlaying', 'join')],
        })
        notices.set(id, dismiss)
      }
      async function poll() {
        try {
          const rows = await sessions()
          if (!current()) return
          const next = new Map()
          for (const row of rows) {
            const id = row.session_id
            const prior = seen.get(id)
            const local = id === localGameSession.value
            const idle =
              row.inactivity_minutes > 0 && row.input_idle_seconds >= 60 * row.inactivity_minutes
            next.set(id, { idle, local, devices: row.devices })
            if (local) continue
            if (!prior || (idle && !prior.idle) || (row.devices !== prior.devices && !prior.local))
              void announce(row, idle)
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
