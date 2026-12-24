import { onMounted, onBeforeUnmount } from 'vue'
import { logger } from 'src/shared/utils/logger'

export function useGameShortcuts({
  desktop,
  shortcuts,
  embedded,
  gameDialog,
  editing,
  gameVideo,
  toggleMouseCapture,
  requestExit,
  stream,
  toolbarVisible,
  toggleGameVideo,
  toggleMixer,
  twitchOpen,
  showDebug,
  dismissDialog,
  controllerMenu,
  onPadMenu,
  resumeDesktop,
  emit,
}) {
  function onKeyDown(e) {
    const chord = e.ctrlKey && e.altKey && e.shiftKey
    const code =
      e.code && e.code !== 'Unidentified'
        ? e.code
        : /^[a-z]$/i.test(e.key)
          ? 'Key' + e.key.toUpperCase()
          : e.key
    const action = code === 'F11' ? 'fullscreen' : chord && shortcuts[code]
    if (desktop && action && (embedded.value || action === 'controls')) {
      if (e.target?.closest?.('input,textarea,[contenteditable=true]')) return
      e.preventDefault()
      e.stopImmediatePropagation()
      if (e.repeat || gameDialog.value || editing.value || gameVideo.value?.visible) return
      if (action === 'controls') return toggleMouseCapture()
      if (action === 'fullscreen') return onFullscreen()
      if (action === 'exit') return requestExit()
      if (action === 'minimize') {
        stream.releaseInputs()
        return import('@tauri-apps/api/window')
          .then(({ getCurrentWindow }) => getCurrentWindow().minimize())
          .catch((error) => logger.warn('Minimize', error))
      }
      if (['picker', 'mixer', 'broadcast', 'stats'].includes(action)) {
        if (document.pointerLockElement) document.exitPointerLock?.()
        toolbarVisible.value = true
        if (action === 'picker') return toggleGameVideo()
        if (action === 'mixer') return toggleMixer()
        if (action === 'broadcast') twitchOpen.value = !twitchOpen.value
        if (action === 'stats') showDebug.value = !showDebug.value
        return
      }
      return gameVideo.value?.action(action)
    }
    if (gameDialog.value) {
      if (e.key === 'Escape') dismissDialog()
      return
    }
    if (
      desktop &&
      (!embedded.value || toolbarVisible.value) &&
      e.key === 'Escape' &&
      !editing.value &&
      !gameVideo.value?.visible
    ) {
      e.preventDefault()
      e.stopImmediatePropagation()
      if (controllerMenu.value) onPadMenu('back')
      else resumeDesktop()
      return
    }
    if (!desktop && e.ctrlKey && e.key === 'm') {
      if (e.repeat) return
      e.preventDefault()
      e.stopPropagation()
      toolbarVisible.value = !toolbarVisible.value
    }
  }

  function onFullscreen() {
    if (desktop) return emit('fullscreen')
    stream.toggleFullscreen()
    document.activeElement?.blur()
    toolbarVisible.value = false
  }

  onMounted(() => window.addEventListener('keydown', onKeyDown, true))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKeyDown, true))

  return { onFullscreen }
}
