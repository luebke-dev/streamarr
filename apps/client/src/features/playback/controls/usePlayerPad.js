import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { targets, neighbour } from 'src/shared/navigation/tvNavigation'
import { androidPlayerPads } from 'src/platform/android/playerPads'
import { useGamepadShortcuts } from 'src/shared/navigation/useCouchMode'

const directions = ['up', 'down', 'left', 'right']
// The video player has a persistent header and a single bar spanning all columns.
function adjacentRow(element, action, buttons) {
  const match = (selector) => buttons.find((node) => node.matches(selector))
  if (action === 'up') {
    if (element.closest('.tools')) return match('.seek-track input')
    if (element.closest('.seek-track, .up-next, .skip-overlay')) return match('[data-tv-default]')
    if (element.closest('.transport'))
      return match('header [data-test="player-favorite"]') || match('header button')
  }
  if (action === 'down') {
    if (element.closest('header')) return match('[data-tv-default]')
    if (element.closest('.transport'))
      return match('.skip-overlay, .up-next button, .seek-track input')
    if (element.closest('.up-next, .skip-overlay')) return match('.seek-track input')
    if (element.closest('.seek-track')) return match('.tools-end button')
  }
}

// The common reader owns SDL, Android and browser gamepads. Only the player knows
// which episode, tracks and timeline are actually available.
export function usePlayerPad({ root, props, emit, locked, panel, preview, toggle, labels }) {
  const browsing = ref(false)
  const scrubbing = ref(false)
  const navigating = computed(() => browsing.value || !!panel.value)
  const canSeek = () => !props.busy && props.duration > 0
  const enabled = () => props.padEnabled

  let panelOpener
  function resetPad() {
    panelOpener = null
    browsing.value = false
    if (scrubbing.value) preview.value = null
    scrubbing.value = false
  }
  watch([enabled, locked], resetPad)
  watch(
    () => props.controlsVisible,
    (visible) => {
      if (!visible) resetPad()
    },
  )
  // Only a panel opened while browsing the toolbar returns there. Direct
  // shortcuts (X, Y) go straight back to transport mode when dismissed.
  watch(panel, (value, previous) => {
    if (value) {
      if (!previous && browsing.value && root.value?.contains(document.activeElement))
        panelOpener = document.activeElement
      return
    }
    const opener = panelOpener
    panelOpener = null
    if (!opener || !browsing.value) return resetPad()
    void nextTick(() => {
      if (!browsing.value || panel.value) return
      if (root.value?.contains(opener)) focus(opener)
      else focusFirst()
    })
  })
  function back() {
    if (locked.value) locked.value = false
    else if (panel.value) emit('dismiss')
    else if (browsing.value || scrubbing.value) resetPad()
    else if (props.fullscreen) emit('toggle-fullscreen')
    else emit('close')
  }
  function step(seconds) {
    if (!canSeek()) return
    const start = scrubbing.value ? preview.value : props.position
    preview.value = Math.max(0, Math.min(props.duration, start + seconds))
    scrubbing.value = true
  }
  function accept() {
    if (!scrubbing.value) return emit('toggle-pause')
    const seconds = preview.value
    resetPad()
    if (canSeek() && seconds !== null) emit('seek-to', seconds)
  }
  function adjustVolume(direction) {
    if (props.volume == null) return
    const start = props.muted ? 0 : props.volume
    emit('volume-change', Math.min(100, Math.max(0, start + direction * 5)))
  }
  function scopeForFocus() {
    return panel.value ? root.value?.querySelector('.panel:not([hidden])') : root.value
  }
  function focusFirst() {
    const scope = scopeForFocus()
    if (!scope) return
    const target = panel.value
      ? scope.querySelector('[aria-current=true]') ||
        targets(scope, 'button,select,input').values().next().value
      : scope.querySelector('.skip-overlay, .up-next button, [data-tv-default]')
    focus(target)
  }
  function openPanel(name) {
    resetPad()
    const opening = panel.value !== name
    toggle(name)
    if (opening) return nextTick(focusFirst)
  }
  function focus(element) {
    element?.focus({ preventScroll: true })
    if (panel.value) element?.scrollIntoView?.({ block: 'nearest' })
  }

  function navigate(action) {
    const scope = scopeForFocus()
    if (!scope) return
    const controls = targets(scope, 'button,select,input')
    const focused = [...controls].find(([, el]) => el === document.activeElement)
    if (!focused) return focusFirst()
    const [id, element] = focused
    if (action === 'activate') {
      if (element.matches('button')) {
        // A slot can open a different panel in the parent. Wait for v-model
        // and the new controls before moving focus into it.
        const previousPanel = panel.value
        element.click()
        return nextTick(() => {
          if (panel.value && panel.value !== previousPanel) focusFirst()
          else if (previousPanel && !panel.value) resetPad()
        })
      } else if (panel.value) emit('dismiss')
      else resetPad()
      return
    }
    if (action === 'left' || action === 'right') {
      const delta = action === 'right' ? 1 : -1
      // A narrow display puts the actions on a second row. Keep the same
      // left/right order and access to Back regardless of the viewport.
      if (element.closest('header')) {
        const row = [...controls.values()].filter((el) => el.closest('header'))
        return focus(row[row.indexOf(element) + delta])
      }
      if (element.matches('select')) {
        const previous = element.selectedIndex
        element.selectedIndex = Math.min(element.options.length - 1, Math.max(0, previous + delta))
        if (previous !== element.selectedIndex)
          element.dispatchEvent(new Event('change', { bubbles: true }))
        return
      }
      if (element.matches('input[type=range]:not(.volume)')) {
        if (element.closest('.seek-track')) {
          browsing.value = false
          return step(10 * delta)
        }
        element.stepUp(delta)
        return element.dispatchEvent(new Event('input', { bubbles: true }))
      }
    }
    // Wide rows are often too far apart horizontally for the ordinary grid.
    // Give each row an explicit route to its neighbours, including the volume slider.
    if (!panel.value) {
      const row = adjacentRow(element, action, [...controls.values()])
      if (row) return focus(row)
    }
    const items = [...controls].map(([key, node]) => {
      const { x, y, width, height } = node.getBoundingClientRect()
      return { id: key, x, y, width, height }
    })
    focus(controls.get(neighbour(items, id, action)))
  }

  function handle(action) {
    emit('activity')
    if (action === 'back') return back()
    if (locked.value) return
    if (action === 'menu') {
      if (navigating.value || scrubbing.value) return back()
      browsing.value = true
      return nextTick(focusFirst)
    }
    // X and Y normally play a library card or open search.
    if (action === 'play' && props.tracks) return openPanel('tracks')
    if (action === 'search' && canSeek()) return openPanel('chapters')
    if (action === 'volumeUp' || action === 'volumeDown')
      return adjustVolume(action === 'volumeUp' ? 1 : -1)
    if (navigating.value) {
      if (directions.includes(action) || action === 'activate') navigate(action)
      return
    }
    if (action === 'activate') return accept()
    if (action === 'left' || action === 'right') return step(action === 'right' ? 10 : -10)
    if (action === 'leftBumper' || action === 'rightBumper') {
      const direction = action === 'rightBumper' ? 1 : -1
      if (scrubbing.value) step(60 * direction)
      else if (canSeek()) emit('seek', 10 * direction)
      return
    }
    if (scrubbing.value || props.busy) return
    if (action === 'up' || action === 'down') return adjustVolume(action === 'up' ? 1 : -1)
    if (action === 'view') return emit('toggle-fullscreen')
    if (action === 'leftTrigger' && props.hasPrevious) emit('previous')
    if (action === 'rightTrigger' && props.hasNext) emit('next')
  }

  function legend() {
    if (locked.value) return [['B', 'playPage.nativePlayback.unlock']]
    if (scrubbing.value)
      return [
        ['← →', 'couch.seek'],
        ['LB / RB', 'couch.minute'],
        ['A', 'common.confirm'],
        ['B', 'common.cancel'],
      ]
    if (navigating.value) {
      const adjusting = document.activeElement?.matches('select,input[type="range"]:not(.volume)')
      return [
        [adjusting ? '↑ ↓' : '✚', 'couch.navigate'],
        ...(adjusting ? [['← →', 'couch.step']] : []),
        ['A', adjusting ? 'couch.finish' : 'common.select'],
        ['B', 'couch.back'],
      ]
    }
    const keys = [
      ['A', props.isPaused ? 'common.play' : 'common.pause'],
      ['B', 'couch.back'],
    ]
    if (props.tracks) keys.push(['X', 'couch.tracks'])
    if (canSeek())
      keys.push(
        ['Y', 'playPage.nativePlayback.chapters'],
        ['← →', 'couch.preview'],
        ['LB / RB', 'couch.seek'],
      )
    if (!props.busy && props.hasPrevious) keys.push(['LT', labels.value.previous])
    if (!props.busy && props.hasNext) keys.push(['RT', labels.value.next])
    if (props.volume != null) keys.push(['RS ↕', 'playPage.nativePlayback.volume'])
    if (!props.busy)
      keys.push(['⧉', props.fullscreen ? 'player.exitFullscreen' : 'player.fullscreen'])
    keys.push(['☰', 'couch.controls'])
    return keys
  }
  useGamepadShortcuts({
    listenPads: props.nativePlayer ? androidPlayerPads : null,
    enabled,
    handle,
    legend,
    reset: resetPad,
    target: () => (locked.value ? root.value?.parentElement : root.value),
  })

  // TV remotes use focus and dedicated transport keys, independent of the
  // physical gamepad mapping. Native menus and dialogs always take priority.
  function remote(event) {
    if (!enabled() || event.defaultPrevented || document.querySelector('.q-menu,.q-dialog__inner'))
      return
    const action = event.detail
    if (
      !directions.includes(action) &&
      !['activate', 'menu', 'search', 'back', 'escape', 'play', 'rewind', 'forward'].includes(
        action,
      )
    )
      return
    event.preventDefault()
    event.stopImmediatePropagation()
    emit('activity')
    if (action === 'back' || action === 'escape') return back()
    if (locked.value) return
    if (action === 'menu') return toggle('settings')
    if (action === 'search') return toggle('chapters')
    if (action === 'play') {
      if (props.isPaused) emit('toggle-pause')
      return
    }
    if (action === 'rewind' || action === 'forward')
      return emit('seek', action === 'forward' ? 10 : -10)
    if (
      action === 'activate' &&
      (scrubbing.value || (!panel.value && !root.value?.contains(document.activeElement)))
    )
      return accept()
    navigate(action)
  }
  onMounted(() => document.addEventListener('streamarr-tv', remote, true))
  onBeforeUnmount(() => document.removeEventListener('streamarr-tv', remote, true))
  return { navigating, scrubbing, resetPad }
}
