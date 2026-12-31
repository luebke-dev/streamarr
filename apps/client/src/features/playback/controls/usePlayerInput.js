import { ref, watch, onMounted, onBeforeUnmount } from 'vue'

// Keyboard, mouse and touch have the same behavior on every video surface.
// Physical controllers go through usePlayerPad and the single gamepad reader.
export function usePlayerInput(
  props,
  emit,
  {
    locked,
    panel,
    controlsVisible,
    showControls,
    togglePanel,
    dismiss,
    brightness,
    volume,
    adjustBrightness,
    adjustVolume,
    toggleMute,
  },
) {
  let backgroundTimer
  function backgroundClick(event) {
    if (panel.value) return dismiss()
    if (
      locked.value ||
      props.busy ||
      !props.loaded ||
      !controlsVisible.value ||
      event.pointerType === 'touch' ||
      event.sourceCapabilities?.firesTouchEvents
    )
      return
    // A double-click changes fullscreen without briefly resuming a paused film.
    clearTimeout(backgroundTimer)
    if (event.detail <= 1)
      backgroundTimer = setTimeout(() => {
        if (!locked.value && !panel.value && !props.mini) emit('toggle-pause')
      }, 260)
  }
  function wheel(e) {
    if (locked.value || !e.deltaY || e.target.closest('.panel')) return
    e.preventDefault()
    adjustVolume(volume.value - Math.sign(e.deltaY) * 5)
  }
  function doubleClick(e) {
    clearTimeout(backgroundTimer)
    if (
      locked.value ||
      e.sourceCapabilities?.firesTouchEvents ||
      e.target.closest('button,footer,header,.up-next,.panel')
    )
      return
    emit('toggle-fullscreen')
  }
  function keyboard(e) {
    if (
      props.mini ||
      e.altKey ||
      e.ctrlKey ||
      e.metaKey ||
      e.defaultPrevented ||
      document.querySelector('.q-dialog__inner,.q-menu') ||
      e.target.closest?.('input,select,textarea,[contenteditable=true],[role=slider],.q-slider')
    )
      return
    if (e.key === ' ' && e.target.closest?.('button:focus-visible')) return
    if (locked.value) {
      if (e.key === 'Escape') {
        locked.value = false
        showControls()
      }
      return
    }
    const toggle = () => {
      if (!e.repeat && !props.busy) emit('toggle-pause')
    }
    const action = {
      ' ': toggle,
      k: toggle,
      ArrowLeft: () => emit('seek', -10),
      ArrowRight: () => emit('seek', 10),
      ArrowUp: () => adjustVolume(volume.value + 5),
      ArrowDown: () => adjustVolume(volume.value - 5),
      f: () => emit('toggle-fullscreen'),
      m: toggleMute,
      Escape: () => {
        if (panel.value) dismiss()
        else if (props.fullscreen) emit('toggle-fullscreen')
      },
    }[e.key]
    if (typeof action !== 'function') return
    e.preventDefault()
    e.stopPropagation()
    showControls()
    action()
  }
  const feedback = ref(null)
  let feedbackTimer
  function showFeedback(type, value) {
    feedback.value = {
      icon: type === 'brightness' ? 'mdi-white-balance-sunny' : 'mdi-volume-high',
      value,
    }
    clearTimeout(feedbackTimer)
    feedbackTimer = setTimeout(() => {
      feedback.value = null
    }, 750)
  }
  let touch, longPress, lastTap
  function clearTouch() {
    clearTimeout(longPress)
    touch = null
  }
  function touchStart(e) {
    if (
      e.pointerType !== 'touch' ||
      locked.value ||
      !e.isPrimary ||
      !!panel.value ||
      e.target.closest('button,header,footer,.panel,.up-next,.skip-overlay')
    )
      return
    clearTouch()
    touch = { x: e.clientX, y: e.clientY, volume: volume.value, brightness: brightness.value }
    longPress = setTimeout(() => {
      if (props.tracks) togglePanel('tracks')
      lastTap = null
      clearTouch()
    }, 600)
  }
  function touchMove(e) {
    if (!touch || !e.isPrimary || e.pointerType !== 'touch') return
    const delta = (touch.y - e.clientY) / window.innerHeight
    if (Math.abs(delta) < 0.025 && !touch.moved) return
    clearTimeout(longPress)
    lastTap = null
    touch.moved = true
    if (touch.x < window.innerWidth / 2) {
      adjustBrightness(touch.brightness + delta * 200)
      showFeedback('brightness', Math.round((brightness.value + 100) / 2))
    } else {
      adjustVolume(touch.volume + delta * 100)
      showFeedback('volume', volume.value)
    }
  }
  function touchEnd(e) {
    if (!touch || !e.isPrimary) return
    if (!touch.moved && !props.busy) {
      const side = touch.x / window.innerWidth
      if (
        lastTap &&
        e.timeStamp - lastTap.time < 300 &&
        Math.hypot(lastTap.x - touch.x, lastTap.y - touch.y) < 60 &&
        (side < 0.4 || side > 0.6)
      ) {
        emit('seek', side < 0.4 ? -10 : 10)
        lastTap = null
      } else lastTap = { x: touch.x, y: touch.y, time: e.timeStamp }
    }
    clearTouch()
  }

  function clearPending() {
    clearTimeout(backgroundTimer)
    clearTimeout(feedbackTimer)
    feedback.value = lastTap = null
    clearTouch()
  }
  watch([() => props.itemGuid, () => props.mini, locked], clearPending)
  onMounted(() => window.addEventListener('keydown', keyboard, true))
  onBeforeUnmount(() => {
    clearPending()
    window.removeEventListener('keydown', keyboard, true)
  })
  return {
    wheel,
    backgroundClick,
    doubleClick,
    feedback,
    touchStart,
    touchMove,
    touchEnd,
    clearTouch,
  }
}
