import { ref } from 'vue'
import { listenAndroidPad } from 'src/platform/android/game'
import { padReader } from 'src/shared/navigation/tvNavigation'
import { localGamepads, neutral, padHeld, sendGamepadChanges } from './gamepads'
import { useGameRumble } from './useGameRumble'

// All browser/Android seats use the same device reader and the same wire
// protocol. Desktop SDL injects its own physical input but shares the menu.
export function useStreamGamepads({
  android,
  controllers,
  onInputReset,
  onPadMenu,
  inputBlocked,
  streaming,
  quality,
  rumbleEnabled,
  phoneRumble,
  inputTransport,
  sendInput,
  releaseInputs,
}) {
  const controllerConnected = ref(false)
  const controllerName = ref('')
  let gamepadTransport = null
  let suspended = false
  let browserPad
  let remove
  const states = new Map()
  const waiting = new Set()
  const { rumble, stopRumble } = useGameRumble({
    android,
    controllerConnected,
    streaming,
    quality,
    rumbleEnabled,
    phoneRumble,
    browserPad: () => browserPad,
    isSuspended: () => suspended,
  })
  const sentPads = new Map()
  function syncGamepad(state, player = 0) {
    const transport = inputTransport()
    if (!transport) {
      sentPads.clear()
      return
    }
    if (transport !== gamepadTransport) sentPads.clear()
    gamepadTransport = transport
    const previous = sentPads.get(player)
    const messages = transport.sendPad ? [] : null
    function send(message) {
      if (player) message.player = player
      if (messages) messages.push(JSON.stringify(message))
      else sendInput(message)
    }
    const next = sendGamepadChanges(previous, state, send)
    if (messages?.length) transport.sendPad(messages, state.eventTime)
    sentPads.set(player, next)
  }

  function releaseSeat(player) {
    if (!sentPads.has(player)) return
    syncGamepad(neutral, player)
    sentPads.delete(player)
  }

  function releaseGamepad() {
    stopRumble()
    for (const index of [...sentPads.keys()]) releaseSeat(index)
    gamepadTransport = null
  }
  function touchGamepad(state) {
    if (controllerConnected.value || suspended || !streaming.value || document.hidden) return
    syncGamepad(state)
  }

  let viewTimer
  function cancelView() {
    clearTimeout(viewTimer)
    viewTimer = undefined
  }
  const readMenu = padReader()
  let repeat
  function resetMenu() {
    clearTimeout(repeat)
    readMenu([], 0)
  }
  function navigateMenu(state = states.get(0)) {
    clearTimeout(repeat)
    if (!state || !menu || suspended || document.hidden) return
    const { sticks, buttons } = state
    const [x, y, rx, ry] = sticks
    const axes =
      Math.max(Math.abs(rx), Math.abs(ry)) > Math.max(Math.abs(x), Math.abs(y)) ? [rx, ry] : [x, y]
    const pad = {
      index: 0,
      mapping: 'standard',
      axes,
      buttons: buttons.map((pressed) => ({ pressed })),
    }
    const actions = readMenu([pad], performance.now())
    // Native pads send changes only. Use the same hold/repeat timing as couch mode.
    if (
      !browserPad &&
      states.has(0) &&
      (buttons.slice(12).some(Boolean) || axes.some((v) => Math.abs(v) > 0.55))
    )
      repeat = setTimeout(navigateMenu, 40)
    for (const action of actions) {
      if (!menu) break
      onPadMenu?.(action)
    }
  }

  let menu = false
  function capturePad(enabled) {
    if (menu === enabled) return
    menu = enabled
    resetMenu()
    cancelView()
    releaseGamepad()
    for (const [player, state] of states) if (padHeld(state)) waiting.add(player)
  }
  function sendState(player, state) {
    if (player === 0 && viewTimer) {
      state = { ...state, buttons: state.buttons.map((pressed, i) => i !== 8 && pressed) }
    }
    syncGamepad(state, player)
  }

  // Native input is edge-triggered. A new channel gets a full snapshot of
  // every connected seat even when no button changed during the handoff.
  function resyncGamepads() {
    if (menu || !streaming.value || suspended || document.hidden) return
    for (const [player, state] of states) {
      if (!waiting.has(player)) sendState(player, state)
    }
  }

  function onNativeButton(state, before) {
    // Android may reserve Guide. Briefly defer only View so View + Menu
    // opens the overlay without changing the camera or pausing the game.
    if (state.buttons[8] && state.buttons[9] && !before.buttons[9] && (menu || viewTimer)) {
      cancelView()
      onPadMenu?.('guide')
      return
    }
    if (menu) return navigateMenu(state)
    if (onPadMenu && state.buttons[8] && !before.buttons[8] && !state.buttons[9]) {
      viewTimer = setTimeout(() => {
        viewTimer = undefined
        resyncGamepads()
      }, 240)
    } else if (viewTimer && !state.buttons[8]) {
      cancelView()
      if (streaming.value) syncGamepad(before)
    }
    if (streaming.value) sendState(0, state)
  }

  function disconnect(player) {
    states.delete(player)
    waiting.delete(player)
    releaseSeat(player)
    if (player !== 0) return
    resetMenu()
    cancelView()
    stopRumble()
    controllerConnected.value = false
    controllerName.value = ''
    browserPad = undefined
  }
  function onPad(player, state, device) {
    if (!state) return disconnect(player)
    const before = states.get(player) || neutral
    if (player === 0) {
      if (!controllerConnected.value) releaseSeat(0) // release any active touch input
      controllerConnected.value = true
      controllerName.value = device?.id || state.name || ''
      browserPad = device
    }
    states.set(player, state)
    if (suspended || document.hidden) return
    if (waiting.has(player)) {
      if (!padHeld(state)) waiting.delete(player)
      return
    }
    if (player === 0 && !device) return onNativeButton(state, before)
    if (menu) {
      if (player === 0) navigateMenu(state)
      return
    }
    if (streaming.value) syncGamepad(state, player)
  }

  function bindGamepads() {
    remove?.()
    remove = localGamepads({
      count: controllers,
      listen: android ? listenAndroidPad : null,
      onPad,
      onGuide: () => {
        if (!suspended && !document.hidden) onPadMenu?.('guide')
      },
      onReset() {
        onInputReset?.()
        resetControls()
      },
    })
  }
  function unbindGamepads() {
    cancelView()
    resetMenu()
    remove?.()
    remove = undefined
    releaseGamepad()
    states.clear()
    waiting.clear()
  }
  function resetControls() {
    resetMenu()
    cancelView()
    releaseInputs()
    states.clear()
    releaseGamepad()
  }
  function suspendGamepad() {
    resetControls()
    suspended = true
  }
  function resumeGamepad() {
    // Refocusing a window must not return control to the game behind a dialog.
    suspended = document.hidden || (inputBlocked() && !menu)
  }

  return {
    controllerConnected,
    controllerName,
    capturePad,
    navigateMenu,
    resetControls,
    suspendGamepad,
    resumeGamepad,
    bindGamepads,
    unbindGamepads,
    releaseGamepad,
    resyncGamepads,
    rumble,
    stopRumble,
    touchGamepad,
    syncGamepad,
    isSuspended: () => suspended,
  }
}
