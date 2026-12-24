import { computed, ref, watch } from 'vue'
import { targets, neighbour } from 'src/shared/navigation/tvNavigation'

export function useGameMenu({
  desktop,
  android,
  controllerConnected,
  gameDialog,
  toolbarVisible,
  gameVideo,
  settingsOpen,
  stream,
  editing,
  twitchOpen,
  keyboard,
  wrapper,
  controllerMenu,
  dismissDialog,
}) {
  const focusLabel = ref('')
  const padMenu = computed(
    () =>
      (desktop
        ? controllerMenu.value
        : controllerConnected.value && (android || controllerMenu.value)) &&
      (toolbarVisible.value || !!gameDialog.value || !!gameVideo.value?.visible),
  )
  const menuScope = computed(() => {
    if (!padMenu.value || gameVideo.value?.visible) return ''
    if (gameDialog.value) return '.exit-layer'
    if (gameVideo.value?.optionsOpen) return '.pip-options'
    if (gameVideo.value?.mixer) return '.audio-mixer'
    if (settingsOpen.value) return '.pad-options'
    return '.stream-toolbar'
  })
  let focused
  let lastTool
  function focusControl(el) {
    focused?.removeAttribute('data-tv-focus')
    focused = el
    focusLabel.value = ''
    if (!el) return
    el.setAttribute('data-tv-focus', '')
    el.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
    if (menuScope.value === '.stream-toolbar') {
      focusLabel.value = el.getAttribute('aria-label') || el.textContent.trim()
      lastTool = el
    }
  }
  function navigateControls(action) {
    const root = menuScope.value && wrapper.value?.querySelector(menuScope.value)
    if (!root) return focusControl(null)
    const buttons = [
      ...targets(root, 'button, summary, input[type="range"], [role="switch"]').values(),
    ]
    if (!buttons.includes(focused)) {
      focusControl(buttons.includes(lastTool) ? lastTool : buttons[0])
      return
    }
    if (action === 'activate') {
      focused.click()
      return
    }
    if (!['left', 'right', 'up', 'down'].includes(action)) return
    if (focused.type === 'range' && ['left', 'right'].includes(action)) {
      const steps = focused.max === '100' && !focused.step ? 5 : 1
      if (action === 'left') focused.stepDown(steps)
      else focused.stepUp(steps)
      focused.dispatchEvent(new Event('input', { bubbles: true }))
      focused.dispatchEvent(new Event('change', { bubbles: true }))
      return
    }
    const grid = buttons.map((id) => {
      const { left: x, top: y, width, height } = id.getBoundingClientRect()
      return { id, x, y, width, height }
    })
    focusControl(neighbour(grid, focused, action))
  }
  watch(
    padMenu,
    (active) => {
      stream.capturePad(active)
      if (!active) lastTool = null
    },
    { flush: 'sync' },
  )
  watch(menuScope, () => navigateControls(), { flush: 'post' })

  function onPadMenu(action) {
    if (editing.value) return
    const video = gameVideo.value
    if (gameDialog.value) {
      if (action === 'back' || action === 'guide') return dismissDialog()
      return navigateControls(action)
    }
    if (video?.moving) return video.moveFrame(action)
    if (action === 'guide') {
      if (!android && !controllerMenu.value) {
        controllerMenu.value = true
        toolbarVisible.value = true
        return
      }
      if (video?.visible) {
        video.dismiss()
        toolbarVisible.value = false
      } else toolbarVisible.value = !toolbarVisible.value
      return
    }
    if (video?.visible) return video.navigate(action)
    if (action === 'back') {
      if (video?.optionsOpen) video.optionsOpen = false
      else if (video?.mixer) video.mixer = false
      else if (settingsOpen.value) settingsOpen.value = false
      else if (twitchOpen.value) twitchOpen.value = false
      else if (keyboard.value) keyboard.value = false
      else toolbarVisible.value = false
      return
    }
    navigateControls(action)
  }

  return { padMenu, focusLabel, navigateControls, onPadMenu }
}
