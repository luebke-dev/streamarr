// QSlider owns stepping, snapping, limits, direction and accessibility. A sequence
// of keydowns followed by one keyup previews the value and commits @change once.
const keys = {
  left: ['ArrowLeft', 37],
  right: ['ArrowRight', 39],
  leftBumper: ['PageDown', 34],
  rightBumper: ['PageUp', 33],
}

export function sliderEdit() {
  let track = null
  let lastKey = null

  function finish() {
    if (!track) return
    track.removeAttribute('data-tv-adjusting')
    if (lastKey && track.isConnected) track.dispatchEvent(new KeyboardEvent('keyup', lastKey))
    track = lastKey = null
  }

  function handle(action, current, scope) {
    if (track && (!track.isConnected || !scope.contains(track) || track !== current)) finish()
    if (
      current?.matches?.(
        '[role="slider"][aria-disabled="true"],[role="slider"][aria-readonly="true"]',
      )
    ) {
      finish()
      return action === 'activate'
    }
    if (!track) {
      if (action !== 'activate' || !current?.matches?.('[role="slider"]')) return false
      track = current
      track.setAttribute('data-tv-adjusting', '')
      return true
    }
    if (keys[action]) {
      const [key, keyCode] = keys[action]
      lastKey = { key, code: key, keyCode, cancelable: true }
      track.dispatchEvent(new KeyboardEvent('keydown', lastKey))
    } else if (['activate', 'back', 'escape', 'up', 'down'].includes(action)) {
      finish()
      return action !== 'up' && action !== 'down'
    }
    return true
  }

  return { handle, finish }
}
