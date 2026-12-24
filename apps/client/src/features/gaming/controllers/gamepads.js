const xboxButtons = [0, 1, 2, 3, 4, 5, -1, -1, 6, 7, 9, 10, 11, 12, 13, 14]
export const neutral = { buttons: Array(16).fill(false), sticks: [0, 0, 0, 0], triggers: [0, 0] }

export function padHeld(state) {
  return (
    state.buttons.some(Boolean) ||
    state.triggers.some(Boolean) ||
    state.sticks.some((v) => Math.abs(v) > 0.35)
  )
}

export function readGamepad(pad) {
  const rawXbox = rawXboxMapping(pad)
  const axis = (i) => Math.max(-1, Math.min(1, pad.axes[i] || 0))
  const sticks = (rawXbox ? [0, 1, 3, 4] : [0, 1, 2, 3]).map(axis)
  const buttons = neutral.buttons.map((_, i) => {
    const button = pad.buttons[rawXbox ? xboxButtons[i] : i]
    return Boolean(button?.pressed || button?.value > 0.5)
  })
  if (rawXbox && pad.axes.length >= 8) {
    buttons.splice(12, 4, axis(7) < -0.5, axis(7) > 0.5, axis(6) < -0.5, axis(6) > 0.5)
  }
  const triggers = [0, 1].map((i) => {
    const button = pad.buttons[6 + i]
    const value = rawXbox ? (axis(i ? 5 : 2) + 1) / 2 : (button?.value ?? Number(buttons[6 + i]))
    return Math.round(Math.max(0, Math.min(1, value)) * 255)
  })
  // The digital event also feeds RetroArch. Send analog pressure last
  // because a digital edge writes 0/255 on the virtual Xbox device.
  buttons[6] = triggers[0] > 64
  buttons[7] = triggers[1] > 64
  return { buttons, sticks, triggers }
}

// Keep physical slots stable. Unplugging P1 must never move P2 to the
// host's character. Android assigns these slots at its native event source.
export function localGamepads({ count, listen, onPad, onGuide, onReset, replayNative = false }) {
  const slots = Array(count).fill(null)
  const native = Array(count).fill(null)
  let frame
  let paused = document.hidden
  let closed = false
  const guide = new Set()
  let usingNative = false
  function release() {
    for (let i = 0; i < count; i++) {
      if (slots[i] != null || native[i]) onPad(i, null)
    }
    native.fill(null)
    guide.clear()
  }
  function suspend() {
    paused = true
    release()
  }
  function focus() {
    paused = document.hidden
  }
  function visibility() {
    if (document.hidden) suspend()
    else focus()
  }

  const remove = listen?.((state) => {
    if (closed) return
    if (state.reset) {
      release()
      onReset?.()
      return
    }
    if (state.guide) {
      if (!paused) onGuide?.()
      return
    }
    const index = state.player ?? 0
    if (!Number.isInteger(index) || index < 0 || index >= count) return
    if (!usingNative) {
      release()
      slots.fill(null)
      usingNative = true
    }
    if (state.disconnected) {
      native[index] = null
      onPad(index, null)
    } else if (!paused) {
      native[index] = state
      // Button edges can be shorter than a frame.
      onPad(index, state)
    }
  })
  function browserPad(pad) {
    if (closed || usingNative || paused || !pad?.connected) return
    let index = slots.indexOf(pad.index)
    if (index < 0) index = slots.indexOf(null)
    if (index < 0) return
    slots[index] = pad.index
    const pressed = pad.buttons[rawXboxMapping(pad) ? 8 : 16]?.pressed
    if (pressed && !guide.has(index)) onGuide?.()
    if (pressed) guide.add(index)
    else guide.delete(index)
    onPad(index, readGamepad(pad), pad)
  }
  function unplug(index) {
    slots[index] = null
    guide.delete(index)
    onPad(index, null)
  }
  function connected(event) {
    browserPad(event.gamepad)
  }
  function disconnected(event) {
    if (usingNative) return
    if (!event.gamepad) {
      release()
      slots.fill(null)
      return
    }
    const index = slots.indexOf(event.gamepad.index)
    if (index >= 0) unplug(index)
  }
  function update() {
    if (closed) return
    frame = requestAnimationFrame(update)
    if (paused) return
    if (usingNative) {
      // Split-screen peers can become ready or change seats between native
      // events. Single-stream clients only need the original button edges.
      if (replayNative)
        native.forEach((state, i) => {
          if (state) onPad(i, state)
        })
      return
    }
    let pads = []
    try {
      pads = Array.from(navigator.getGamepads?.() || []).filter((p) => p?.connected)
    } catch {
      /* Treat revoked access as unplugging every device. */
    }
    slots.forEach((id, index) => {
      if (id != null && !pads.some((p) => p.index === id)) unplug(index)
    })
    pads.forEach(browserPad)
  }
  window.addEventListener('gamepadconnected', connected)
  window.addEventListener('gamepaddisconnected', disconnected)
  window.addEventListener('blur', suspend)
  window.addEventListener('focus', focus)
  document.addEventListener('visibilitychange', visibility)
  if (typeof requestAnimationFrame === 'function') frame = requestAnimationFrame(update)
  return () => {
    closed = true
    if (frame != null) cancelAnimationFrame(frame)
    window.removeEventListener('gamepadconnected', connected)
    window.removeEventListener('gamepaddisconnected', disconnected)
    window.removeEventListener('blur', suspend)
    window.removeEventListener('focus', focus)
    document.removeEventListener('visibilitychange', visibility)
    remove?.()
    release()
  }
}

export function rawXboxMapping(gamepad) {
  return (
    gamepad.mapping !== 'standard' &&
    gamepad.axes.length >= 6 &&
    /x-?box|045e/i.test(gamepad.id) &&
    gamepad.buttons.length <= 15
  )
}

// Keep deltas relative to the last value on the wire, including a return to zero.
const GAMEPAD_AXIS_EPSILON = 0.01
export function sendGamepadChanges(previous, state, send) {
  state.buttons.forEach((pressed, index) => {
    if (previous?.buttons[index] !== pressed) send({ type: 'gamepadbutton', index, pressed })
  })
  state.triggers.forEach((value, index) => {
    if (previous?.triggers[index] !== value) send({ type: 'gamepadtrigger', index, value })
  })
  const sticks = state.sticks.map((value, index) => {
    const last = previous?.sticks[index]
    if (last === value || (value !== 0 && Math.abs(last - value) < GAMEPAD_AXIS_EPSILON))
      return last
    send({ type: 'gamepadaxis', stick: index < 2 ? 0 : 1, axis: index % 2, value })
    return value
  })
  return { ...state, sticks }
}
