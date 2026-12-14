import { ref, watch } from 'vue'
import { activeGames, gameRoute } from 'src/services/gameSessions'
import { logger } from 'src/utils/logger'

export function useGameResume(gameId, router, warn) {
  const session = ref(null)
  let version = 0

  async function refresh(id, onPlay = false) {
    const current = ++version
    try {
      const rows = await activeGames(false)
      if (current !== version) return
      const matches = rows.filter((s) => s.media_id === id && s.session_id)
      session.value =
        matches.find((s) => s.devices === 0) ??
        matches.find((s) => s.devices < 2) ??
        matches[0] ??
        null
      return session.value
    } catch (error) {
      logger.debug('Game sessions unavailable', error)
      if (onPlay && current === version) warn('viewingHistory.gameSessionCheckFailed')
    }
  }

  watch(
    gameId,
    (id, _, cleanup) => {
      session.value = null
      if (!id) return
      cleanup(() => version++)
      void refresh(id)
    },
    { immediate: true, flush: 'sync' },
  )

  // Only an authoritative empty result may fall through to a fresh launch.
  async function resume() {
    if (!gameId.value) return false
    const previous = session.value
    const target = await refresh(gameId.value, true)
    if (target === undefined) return true
    if (!target) {
      if (!previous) return false
      warn('viewingHistory.gameSessionEnded')
    } else if (target.devices >= 2) {
      warn('viewingHistory.twoDevices')
    } else {
      await router.push(gameRoute(target))
    }
    return true
  }

  return { session, resume }
}
