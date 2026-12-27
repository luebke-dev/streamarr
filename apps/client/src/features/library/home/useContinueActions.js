import { nextTick, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Notify } from 'quasar'
import { audioMediaId } from 'src/features/music/musicTracks'
import { playbackTypeFor } from 'src/shared/composables/useMediaFormatters'
import { historyMediaId, useViewingHistory } from 'src/features/playback/progress/useViewingHistory'
import { receivePlayback, stopPlayback } from 'src/features/remote-control/mediaHandoff'
import { resumableGame } from 'src/features/gaming/sessions/useGameResume'
import {
  activeGames,
  canJoinGame,
  endOwnGame,
  gameRoute,
  isParkedGame,
  ownGame,
} from 'src/features/gaming/sessions/gameSessions'

async function localAudio(action, guid, current) {
  const { useAudioPlayerStore } = await import('src/features/music/audioPlayer')
  const player = useAudioPlayerStore()
  const matches = () => current() && audioMediaId(player.currentTrack) === guid && player.isPlaying
  if (!matches()) return false
  if (action === 'stop') player.close()
  else {
    const { useRemoteControlStore } = await import('src/features/remote-control/remoteControl')
    if (!matches()) return false
    useRemoteControlStore().clearTargetDevice()
    await nextTick()
    if (!matches()) return false
    player.expanded = true
  }
  return true
}

export function useContinueActions(owner, sources, refresh) {
  const { t } = useI18n()
  const router = useRouter()
  const { navigateToPlay } = useViewingHistory()
  const choice = shallowRef(null)
  const busy = ref(false)
  const error = ref('')
  let revision = 0

  function close() {
    revision++
    choice.value = null
    error.value = ''
    busy.value = false
  }
  watch(owner, close, { flush: 'sync' })
  onScopeDispose(close)

  async function play(item, title) {
    if (busy.value || choice.value || !owner()) return
    const guid = historyMediaId(item)
    if (!guid) return
    const token = ++revision
    const game = playbackTypeFor(item.content_type, null) === 'game'
    busy.value = true
    try {
      if (game) {
        let session = item.live
        // A parked card can have awakened, and an old history card can
        // already be running. Never start a second game after a failed lookup.
        if (!session) session = resumableGame(await activeGames(false), guid)
        else if (isParkedGame(session)) {
          session = await ownGame(session.session_id)
          if (token !== revision) return
          if (!session || session.media_id !== guid) {
            Notify.create({ type: 'warning', message: t('viewingHistory.gameSessionEnded') })
            refresh()
            return
          }
        }
        if (token !== revision) return
        if (session) {
          if (isParkedGame(session) && canJoinGame(session))
            return await router.push(gameRoute(session))
          choice.value = { title, guid, game: session }
          return
        }
      } else {
        const players = sources.value.get(guid)
        if (players?.length) {
          choice.value = { title, guid, players }
          return
        }
      }
      await navigateToPlay(item)
    } catch {
      if (token === revision)
        Notify.create({
          type: 'negative',
          message: t(game ? 'viewingHistory.gameSessionCheckFailed' : 'inbox.error'),
        })
    } finally {
      if (token === revision) busy.value = false
    }
  }

  async function gameAction({ game, guid }, action, token) {
    const current = await ownGame(game.session_id)
    if (token !== revision || !current || current.media_id !== guid) return false
    if (action === 'stop') {
      await endOwnGame(current.session_id)
      return true
    }
    if (!canJoinGame(current)) return false
    return !(await router.push(gameRoute(current, isParkedGame(current) ? 'join' : action)))
  }

  async function mediaAction({ guid, players }, action, index, sameOwner) {
    const target = players[index]
    if (!target || action === 'join') return false
    if (target.local) return localAudio(action, guid, sameOwner)
    if (action === 'stop') return stopPlayback(target, guid)
    const received = await receivePlayback(target, router, guid, sameOwner)
    if (received && ['music', 'audio', 'song', 'audiobook'].includes(target.kind)) {
      const { useRemoteControlStore } = await import('src/features/remote-control/remoteControl')
      if (sameOwner()) useRemoteControlStore().clearTargetDevice()
    }
    return received
  }

  async function choose(action, index) {
    const current = choice.value
    if (!current || busy.value || !['stop', 'takeover', 'join'].includes(action)) return
    const token = revision
    const account = owner()
    const sameOwner = () => account && account === owner()
    busy.value = true
    error.value = ''
    try {
      const ok = current.game
        ? await gameAction(current, action, token)
        : await mediaAction(current, action, index, sameOwner)
      if (revision !== token) return
      if (ok) close()
      else error.value = t('viewingHistory.streamChanged')
    } catch (e) {
      if (revision === token)
        error.value = t(
          [404, 409].includes(e.response?.status) ? 'viewingHistory.streamChanged' : 'inbox.error',
        )
    } finally {
      if (revision === token) busy.value = false
      if (sameOwner() && (action === 'stop' || error.value)) refresh()
    }
  }
  return { choice, busy, error, close, play, choose }
}
