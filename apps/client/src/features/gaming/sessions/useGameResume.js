import { computed, onScopeDispose, watch } from 'vue'
import {
  activeGames,
  canJoinGame,
  gameRoute,
  isParkedGame,
} from 'src/features/gaming/sessions/gameSessions'
import { useGameFeed } from './gameFeed'
import { logger } from 'src/shared/utils/logger'

export function resumableGame(rows, id) {
  const matches = rows.filter((s) => s.media_id === id && s.session_id)
  return matches.find(isParkedGame) ?? matches.find(canJoinGame) ?? matches[0] ?? null
}

export function useGameResume(gameId, router, warn, canResume = () => true) {
  // Launcher cards only query sessions when clicked. The detail page uses
  // the same account-scoped feed as Continue, even with a remote target.
  const feed = gameId && useGameFeed(() => gameId.value && 'previews')
  const games = computed(() => feed?.sessions.value ?? [])
  const session = computed(() => (canResume() ? resumableGame(games.value, gameId?.value) : null))
  const preview = computed(() => {
    const matches = games.value.filter(
      (row) =>
        row.media_id === gameId?.value &&
        row.session_id &&
        row.preview_views?.hero !== 'off' &&
        (row.preview_ticket || row.preview),
    )
    return matches.find((row) => !isParkedGame(row)) ?? matches[0]
  })
  let version = 0
  function reset() {
    version++
  }
  if (gameId) watch([gameId, canResume], reset, { flush: 'sync' })
  onScopeDispose(reset)

  // Recheck the join target at click time. A transient failure must never
  // fall through to a new launch or replace the preview with a blank card.
  async function resume(id = gameId?.value) {
    if (!id) return false
    const previous = session.value?.media_id === id
    const current = ++version
    let target
    try {
      target = resumableGame(await activeGames(false), id)
    } catch (error) {
      logger.debug('Game sessions unavailable', error)
      if (current === version) warn('viewingHistory.gameSessionCheckFailed')
      return true
    }
    if (current !== version) return true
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

  return { session, preview, resume, reset }
}
