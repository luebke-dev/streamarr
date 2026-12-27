import { onScopeDispose, ref, watch } from 'vue'
import {
  activeGames,
  canJoinGame,
  gameRoute,
  isParkedGame,
} from 'src/features/gaming/sessions/gameSessions'
import { logger } from 'src/shared/utils/logger'

export function resumableGame(rows, id) {
  const matches = rows.filter((s) => s.media_id === id && s.session_id)
  return matches.find(isParkedGame) ?? matches.find(canJoinGame) ?? matches[0] ?? null
}

export function useGameResume(gameId, router, warn) {
  const session = ref(null)
  let version = 0

  async function refresh(id, onPlay = false) {
    const current = ++version
    try {
      const rows = await activeGames(false)
      if (current !== version) return
      session.value = resumableGame(rows, id)
      return session.value
    } catch (error) {
      logger.debug('Game sessions unavailable', error)
      if (onPlay && current === version) warn('viewingHistory.gameSessionCheckFailed')
    }
  }

  function reset() {
    version++
    session.value = null
  }
  if (gameId) {
    watch(
      gameId,
      (id, _, cleanup) => {
        cleanup(reset)
        if (id) void refresh(id)
      },
      { immediate: true, flush: 'sync' },
    )
  } else {
    // A row of launcher cards only queries sessions when a card is clicked.
    onScopeDispose(reset)
  }

  // Only an authoritative empty result may fall through to a fresh launch.
  async function resume(id = gameId?.value) {
    if (!id) return false
    const previous = session.value?.media_id === id
    const target = await refresh(id, true)
    if (target === undefined) return true
    if (!target) {
      if (!previous) return false
      warn('viewingHistory.gameSessionEnded')
    } else if (!canJoinGame(target)) {
      warn('viewingHistory.twoDevices')
    } else {
      await router.push(gameRoute(target))
    }
    return true
  }

  return { session, resume, reset }
}
