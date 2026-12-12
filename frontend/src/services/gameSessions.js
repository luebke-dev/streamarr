import { ref, watch } from 'vue'
import { Notify } from 'quasar'
import { api } from 'boot/axios'
import { getServerUrl } from 'src/utils/authStorage'
import { logger } from 'src/utils/logger'

export const localGameSession = ref('')

export function gameRoute(session, mode = 'join') {
  return {
    path: '/play/' + encodeURIComponent(session.media_id),
    query: { type: 'game', session: session.session_id, mode },
  }
}

export function endOwnGame(sessionId) {
  return api.post('/api/lightrays/sessions/stop', { session_id: sessionId })
}

export async function activeGames() {
  const { data } = await api.get('/api/lightrays/sessions', { params: { previews: true } })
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
  watch(
    [() => auth.initialized, owner, () => auth.accessToken, localGameSession],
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

export async function publishGameContext(sessionId, stats, media) {
  const resolution = stats?.resolution || ''
  const bounded = (value, max) => Math.min(max, Math.max(0, Math.round(Number(value) || 0)))
  const { data } = await api.post('/api/lightrays/sessions/context', {
    session_id: sessionId,
    resolution: /^\d{1,5}[x×]\d{1,5}$/.test(resolution) ? resolution : '',
    fps: bounded(stats?.fps, 1000),
    ping: bounded(stats?.rtt, 60000),
    loss: bounded(stats?.loss, 100),
    media,
  })
  return data?.elapsed_seconds
}

export async function companionForSession(id) {
  const { data } = await api.get('/api/lightrays/sessions')
  return data.find((row) => row.session_id === id)?.context?.media
}
