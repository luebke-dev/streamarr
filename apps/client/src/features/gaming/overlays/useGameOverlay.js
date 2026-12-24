import { computed, ref, watch } from 'vue'
import { invoke } from '@tauri-apps/api/core'
import { logger } from 'src/shared/utils/logger'

export function useGameOverlay({
  desktop,
  android,
  touchDevice,
  embedded,
  windowFocused,
  interrupted,
  gameDialog,
  editing,
  gameVideo,
  settingsOpen,
  keyboard,
  nativePointer,
  videoRef,
  stream,
  controls,
  sessionClock,
  twitchOpen,
  controllerOnly = false,
}) {
  const toolbarVisible = ref(!android || !touchDevice)
  const toolbarLocked = ref(false)
  const controllerMenu = ref(false)
  const captureMouse = computed(
    () =>
      !controllerOnly &&
      embedded.value &&
      windowFocused.value &&
      !toolbarVisible.value &&
      !interrupted.value &&
      !gameDialog.value &&
      !editing.value &&
      !gameVideo.value?.visible &&
      !gameVideo.value?.mixer &&
      !settingsOpen.value &&
      !keyboard.value,
  )
  function focusGame() {
    if (!nativePointer.value || gameDialog.value || gameVideo.value?.visible || editing.value)
      return
    toolbarVisible.value = false
    videoRef.value?.focus({ preventScroll: true })
  }
  function toggleMouseCapture() {
    if (controllerOnly) {
      if (gameDialog.value || interrupted.value) return
      if (desktop && toolbarVisible.value) resumeDesktop()
      else toolbarVisible.value = !toolbarVisible.value
      return
    }
    if (!desktop) return stream.togglePointerLock()
    if (interrupted.value || gameDialog.value || editing.value || gameVideo.value?.visible) return
    if (!toolbarVisible.value) {
      toolbarVisible.value = true
      return
    }
    resumeDesktop()
    if (!embedded.value) return
    const surface = videoRef.value
    surface?.focus({ preventScroll: true })
    if (!nativePointer.value && controls.value.relative && !document.pointerLockElement) {
      surface?.requestPointerLock?.()?.catch(() => {
        toolbarVisible.value = true
      })
    }
  }
  function toggleToolbarLock() {
    toolbarLocked.value = !toolbarLocked.value
    toolbarVisible.value = desktop || !toolbarLocked.value
  }
  function toggleByTap() {
    if (!toolbarLocked.value && !interrupted.value) toolbarVisible.value = !toolbarVisible.value
  }
  watch(interrupted, (lost) => {
    if (!lost) {
      if (!desktop && toolbarLocked.value) toolbarVisible.value = false
      return
    }
    toolbarVisible.value = true
    settingsOpen.value = keyboard.value = false
  })

  watch(
    () => toolbarVisible.value || interrupted.value,
    (visible) => {
      if (visible) sessionClock.start()
      else sessionClock.stop()
    },
    { immediate: true },
  )
  function resumeDesktop() {
    if (!desktop || gameDialog.value) return
    controllerMenu.value = false
    settingsOpen.value = keyboard.value = twitchOpen.value = false
    if (gameVideo.value) gameVideo.value.mixer = false
    toolbarVisible.value = !embedded.value
    invoke('game_resume_input').catch((error) => logger.debug('Game input', error))
  }
  watch(toolbarVisible, (visible) => {
    if (visible && embedded.value) {
      stream.releaseInputs()
      if (document.pointerLockElement) document.exitPointerLock?.()
    }
    if (!visible) {
      if (embedded.value) keyboard.value = false
      if (desktop && controllerMenu.value) {
        invoke('game_resume_input').catch((error) => logger.debug('Game input', error))
        toolbarVisible.value = !embedded.value
      }
      controllerMenu.value = false
      settingsOpen.value = false
      if (gameVideo.value)
        gameVideo.value.moving = gameVideo.value.optionsOpen = gameVideo.value.mixer = false
    }
  })

  return {
    toolbarVisible,
    toolbarLocked,
    captureMouse,
    focusGame,
    toggleMouseCapture,
    toggleToolbarLock,
    toggleByTap,
    resumeDesktop,
    controllerMenu,
  }
}
