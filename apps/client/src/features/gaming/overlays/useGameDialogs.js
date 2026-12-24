import { nextTick, onScopeDispose, ref, watch } from 'vue'
import { twitchOptions } from 'src/features/gaming/sessions/gamePreferences'
import { endOwnGame } from 'src/features/gaming/sessions/gameSessions'
import { twitchCommand, stopGameSession } from 'src/features/gaming/sessions/coordinatorService'
import { invoke } from '@tauri-apps/api/core'
import { logger } from 'src/shared/utils/logger'

export function useGameDialogs({
  props,
  desktop,
  auth,
  twitchButton,
  gameVideo,
  streaming,
  interrupted,
  gameDialog,
  exiting,
  controllerMenu,
  stream,
  idleLimits,
  padMenu,
  wrapper,
  deviceError,
  navigateControls,
  flushContext,
  status,
  emit,
}) {
  let disposed = false
  onScopeDispose(() => {
    disposed = true
    clearTimeout(exitTimer)
  })
  const exitFailed = ref(false)
  let exitTimer
  function detached() {
    if (stopRequested.value || disposed) return
    clearTimeout(exitTimer)
    stopRequested.value = true
    gameDialog.value = ''
    emit('disconnected')
  }
  const stopRequested = ref(false)
  async function stopRemoteSession() {
    if (!props.sessionId || stopRequested.value || props.attached) return
    stopRequested.value = true
    try {
      await stopGameSession(props.sessionId)
    } catch (e) {
      logger.debug('Failed to stop Coordinator session', e)
    }
  }

  let checkedSession
  watch(
    () => [
      props.sessionId,
      streaming.value && (!desktop || props.desktopState.phase === 'streaming'),
      twitchButton.value?.status,
      interrupted.value,
    ],
    ([id, playing, state, offline]) => {
      if (gameDialog.value === 'twitch' && (!playing || offline || state !== 'off')) dismissDialog()
      if (!playing || offline || !state || state === 'unknown' || checkedSession === id) return
      checkedSession = id
      if (
        props.attached ||
        props.takeover ||
        props.remoteLaunch ||
        // Avoid broadcasting store sign-ins if we know this is a launcher
        // or if the metadata request failed and we cannot tell.
        !props.gameMedia ||
        props.gameMedia.extra_data?.launcher ||
        state !== 'off' ||
        !id ||
        !auth.user?.guid
      )
        return
      if (
        gameDialog.value ||
        gameVideo.value?.visible ||
        (!desktop && document.hidden) ||
        stopRequested.value
      )
        return
      const { startMode } = twitchOptions(auth.user.guid)
      if (startMode === 'ask') openGameDialog('twitch')
      if (startMode === 'yes') void twitchButton.value?.startBroadcast()
    },
  )
  function confirmBroadcast() {
    if (gameDialog.value !== 'twitch') return
    dismissDialog()
    if (streaming.value && !interrupted.value) void twitchButton.value?.startBroadcast()
  }
  function requestExit() {
    openGameDialog('exit')
  }
  function openGameDialog(kind) {
    if (props.partyGuest && !['party', 'exit'].includes(kind)) return
    if (stopRequested.value || gameDialog.value) return
    exitFailed.value = false
    deviceError.value = false
    gameDialog.value = kind
    nextTick(() => wrapper.value?.querySelector('.cancel-exit')?.focus())
    if (document.pointerLockElement) document.exitPointerLock?.()
    if (padMenu.value) stream.releaseInputs()
    else stream.suspendGamepad()
  }

  function dismissDialog() {
    if (exiting.value) return
    gameDialog.value = ''
    stream.resumeGamepad()
    if (desktop && !controllerMenu.value)
      invoke('game_resume_input').catch((error) => logger.debug('Game input', error))
  }

  function exitError() {
    if (stopRequested.value || disposed) return
    exiting.value = ''
    exitFailed.value = true
  }

  async function confirmExit(choice, broadcast, remote = false) {
    if (exiting.value || (!remote && gameDialog.value !== (broadcast ? 'leaveTwitch' : 'exit')))
      return
    // A guest may detach locally but never park, broadcast or end the host's session.
    if (props.partyGuest) return detached()
    const sending = ['starting', 'live'].includes(twitchButton.value?.status)
    if (
      choice === 'keep' &&
      !interrupted.value &&
      sending &&
      !broadcast &&
      idleLimits.leaveMode === 'ask'
    ) {
      gameDialog.value = 'leaveTwitch'
      await nextTick()
      wrapper.value?.querySelector('.cancel-exit')?.focus()
      navigateControls()
      return
    }
    exitFailed.value = false
    exiting.value = choice
    try {
      if (choice === 'keep') {
        // No live socket can acknowledge keep_active during a network outage.
        if (interrupted.value) return detached()
        if ((broadcast || (sending && idleLimits.leaveMode)) === 'stop') {
          try {
            if ((await twitchCommand(props.sessionId, 'stop')) !== 'off') throw new Error()
          } catch {
            gameDialog.value = 'leaveTwitch'
            return exitError()
          }
        }
        gameDialog.value = 'exit'
        // Flush the latest position without holding up a disconnect on a weak link.
        await Promise.race([flushContext(), new Promise((resolve) => setTimeout(resolve, 500))])
        if (disposed || stopRequested.value) return
        if (desktop) await invoke('game_keep_active')
        else if (!stream.keepGameActive()) return exitError()
        if (disposed || stopRequested.value) return
        exitTimer = setTimeout(exitError, 5000)
        return
      }
      await endOwnGame(props.sessionId)
      detached()
    } catch {
      exitError()
    }
  }

  async function onBack() {
    if (props.sessionId && status.value !== 'error') return requestExit()
    await stopRemoteSession()
    emit('back')
  }

  return {
    stopRequested,
    detached,
    requestExit,
    openGameDialog,
    dismissDialog,
    confirmBroadcast,
    confirmExit,
    onBack,
    exitFailed,
  }
}
