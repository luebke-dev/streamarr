import { onMounted, onBeforeUnmount } from 'vue'
import { targets, neighbour } from 'src/shared/navigation/tvNavigation'

// Consume the existing couch reader, including native SDL devices which
// WebKit does not expose. No second poller or duplicate button events.
export function usePlayerPad({ props, emit, panel, toggle, dismiss, showControls, locked }) {
  function handle(event) {
    if (
      !props.desktop ||
      event.defaultPrevented ||
      document.querySelector('.q-menu,.q-dialog__inner')
    )
      return
    const action = event.detail
    if (
      ![
        'activate',
        'menu',
        'search',
        'back',
        'escape',
        'up',
        'down',
        'left',
        'right',
        'play',
        'rewind',
        'forward',
      ].includes(action)
    )
      return
    event.preventDefault()
    event.stopImmediatePropagation()
    showControls()
    if (locked.value) {
      if (action === 'back') locked.value = false
      return
    }
    if (action === 'back' || action === 'escape') return panel.value ? dismiss() : emit('close')
    if (action === 'menu') return toggle('settings')
    if (action === 'search') return toggle('chapters')
    if (action === 'play') return emit('toggle-pause')
    if (action === 'rewind' || action === 'forward')
      return emit('seek', action === 'forward' ? 10 : -10)
    const root = document.querySelector(
      panel.value ? '.native-playback .panel:not([style*="display: none"])' : '.native-playback',
    )
    if (!root) return
    const controls = targets(root, 'button,select,input')
    const focused = [...controls].find(([, el]) => el === document.activeElement)
    const element = focused?.[1]
    if (action === 'activate') {
      if (!element && !panel.value) return emit('toggle-pause')
      if (element?.matches('button')) return element.click()
      if (!element) return controls.values().next().value?.focus()
    }
    if (element && ['left', 'right'].includes(action)) {
      const delta = action === 'right' ? 1 : -1
      if (element.matches('select')) {
        element.selectedIndex = Math.min(
          element.options.length - 1,
          Math.max(0, element.selectedIndex + delta),
        )
        return element.dispatchEvent(new Event('change', { bubbles: true }))
      }
      if (element.matches('input[type=range]')) {
        if (element.dataset.test === 'native-progress') return emit('seek', 10 * delta)
        element.stepUp(delta * (element.classList.contains('volume') ? 5 : 1))
        return element.dispatchEvent(new Event('input', { bubbles: true }))
      }
    }
    const items = [...controls].map(([id, node]) => {
      const { x, y, width, height } = node.getBoundingClientRect()
      return { id, x, y, width, height }
    })
    const id = neighbour(items, focused?.[0], action)
    const next = controls.get(id)
    next?.focus()
    next?.scrollIntoView?.({ block: 'nearest' })
  }
  onMounted(() => document.addEventListener('streamarr-tv', handle, true))
  onBeforeUnmount(() => document.removeEventListener('streamarr-tv', handle, true))
}
