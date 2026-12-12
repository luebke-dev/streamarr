import { computed, ref, watch } from 'vue'

// Fractions of the available travel keep even large controls inside their own
// container when the device rotates or the user changes the pad scale.
export function gamePosition(point) {
  const size = Number.isFinite(point?.size) ? { zoom: point.size / 100 } : {}
  if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.y)) return size
  const x = Math.max(0, Math.min(1, point.x)) * 100
  const y = Math.max(0, Math.min(1, point.y)) * 100
  return {
    ...size,
    left: x + '%',
    top: y + '%',
    right: 'auto',
    bottom: 'auto',
    transform: 'translate(-' + x + '%, -' + y + '%)',
  }
}

export function gameDrag(node, start) {
  const box = node.getBoundingClientRect()
  const host = node.offsetParent.getBoundingClientRect()
  const x = start.clientX - box.left + host.left
  const y = start.clientY - box.top + host.top
  const width = Math.max(1, host.width - box.width)
  const height = Math.max(1, host.height - box.height)
  return (event) => ({
    x: Math.min(1, Math.max(0, (event.clientX - x) / width)),
    y: Math.min(1, Math.max(0, (event.clientY - y) / height)),
  })
}

export function useGameLayout(controls) {
  const draft = ref(null)
  const editing = computed(() => !!draft.value)
  const positions = computed(() => draft.value ?? controls.value.touchLayout ?? {})
  const page = ref('pad')
  const selected = ref('')
  let selectedNode = null
  let anchor = null
  const size = computed({
    get: () => positions.value[selected.value]?.size ?? 100,
    set: (value) => {
      if (!draft.value || !selected.value || !Number.isFinite(value)) return
      const key = selected.value
      draft.value[key] = {
        ...anchor,
        ...draft.value[key],
        size: Math.max(50, Math.min(200, value)),
      }
    },
  })
  let drag = null
  function select(node, point) {
    selectedNode?.removeAttribute?.('data-selected')
    selectedNode = node
    selected.value = node?.dataset.move || ''
    selectedNode?.setAttribute?.('data-selected', '')
    anchor = point
    drag = null
  }
  watch(page, () => select(null), { flush: 'sync' })

  function editLayout() {
    page.value = 'pad'
    draft.value = { ...positions.value }
  }
  function finishLayout(save) {
    if (save && editing.value) controls.value.touchLayout = draft.value
    select(null)
    draft.value = null
  }
  function resetLayout() {
    draft.value = {}
    select(null)
  }
  function intercept(e) {
    if (!editing.value || e.target.closest('.layout-tools')) return
    e.stopPropagation()
    e.preventDefault()
    if (e.type === 'pointerdown') {
      const node = e.target.closest('[data-move]')
      if (drag || !node) return
      const point = gameDrag(node, e)
      select(node, point(e))
      drag = { id: e.pointerId, key: node.dataset.move, point }
      e.currentTarget.setPointerCapture(e.pointerId)
    } else if (drag && drag.id === e.pointerId) {
      if (e.type === 'pointermove') {
        draft.value[drag.key] = { ...draft.value[drag.key], ...drag.point(e) }
      } else drag = null
    }
  }

  return {
    editing,
    positions,
    page,
    selected,
    size,
    editLayout,
    finishLayout,
    resetLayout,
    intercept,
  }
}
