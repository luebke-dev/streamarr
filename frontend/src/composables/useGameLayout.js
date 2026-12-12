import { computed, ref } from 'vue'

// Fractions of the available travel keep even large controls inside their own
// container when the device rotates or the user changes the pad scale.
export function gamePosition(point) {
  if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.y)) return {}
  const x = Math.max(0, Math.min(1, point.x)) * 100
  const y = Math.max(0, Math.min(1, point.y)) * 100
  return {
    left: x + '%',
    top: y + '%',
    right: 'auto',
    bottom: 'auto',
    transform: 'translate(-' + x + '%, -' + y + '%)',
  }
}

export function useGameLayout(controls) {
  const draft = ref(null)
  const editing = computed(() => !!draft.value)
  const positions = computed(() => draft.value ?? controls.value.touchLayout ?? {})
  const page = ref('pad')
  let drag = null

  function editLayout() {
    page.value = 'pad'
    draft.value = { ...positions.value }
  }
  function finishLayout(save) {
    if (save && editing.value) controls.value.touchLayout = draft.value
    draft.value = drag = null
  }
  function resetLayout() {
    draft.value = {}
    drag = null
  }
  function intercept(e) {
    if (!editing.value || e.target.closest('.layout-tools')) return
    e.stopPropagation()
    e.preventDefault()
    if (e.type === 'pointerdown') {
      const node = e.target.closest('[data-move]')
      if (drag || !node) return
      const box = node.getBoundingClientRect()
      const host = node.offsetParent.getBoundingClientRect()
      drag = {
        id: e.pointerId,
        key: node.dataset.move,
        x: e.clientX - box.left + host.left,
        y: e.clientY - box.top + host.top,
        width: Math.max(1, host.width - box.width),
        height: Math.max(1, host.height - box.height),
      }
      e.currentTarget.setPointerCapture(e.pointerId)
    } else if (drag && drag.id === e.pointerId) {
      if (e.type === 'pointermove') {
        draft.value[drag.key] = {
          x: Math.min(1, Math.max(0, (e.clientX - drag.x) / drag.width)),
          y: Math.min(1, Math.max(0, (e.clientY - drag.y) / drag.height)),
        }
      } else drag = null
    }
  }

  return { editing, positions, page, editLayout, finishLayout, resetLayout, intercept }
}
