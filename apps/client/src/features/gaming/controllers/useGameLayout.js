import { computed, ref, watch } from 'vue'
import {
  defaults,
  readPreferences,
  writePreferences,
} from 'src/features/gaming/sessions/gamePreferences'

const controlKeys = [
  'touchMode',
  'touchLayout',
  'gcdSeconds',
  'lockLeft',
  'lockRight',
  'leftControl',
  'movementSpeed',
  'rightControl',
  'cameraSpeed',
  'lockRadius',
  'touchScale',
  'touchFade',
  'touchLens',
  'touchOpacity',
  'touchInset',
  'mouseSpeed',
  'relative',
  'swapMouse',
  'reverseScroll',
  'deadzone',
  'swapFace',
]

// Only controller settings belong to a profile. Encoder settings and audio stay device-wide.
function snapshot(settings) {
  return Object.fromEntries(controlKeys.map((key) => [key, settings[key]]))
}

export function useGameControlProfile(gameId, auth, { temporary = false } = {}) {
  const settings = temporary ? { ...defaults, touchLayout: {} } : readPreferences()
  const profile = settings.touchProfiles?.[gameId]
  const standard = ref(snapshot(settings))
  // The selected layout remains in controls for native clients and older profiles.
  function unpack(record) {
    if (!record?.controls) return { list: [], index: 0 }
    const others = Array.isArray(record.others)
      ? record.others.filter((p) => p?.controls && typeof p.name === 'string')
      : []
    const index =
      Number.isInteger(record.index) && record.index >= 0 && record.index <= others.length
        ? record.index
        : 0
    const list = [...others]
    list.splice(index, 0, record)
    return {
      list: list.map((p) => ({
        name: typeof p.name === 'string' ? p.name : '',
        controls: snapshot({ ...standard.value, ...p.controls }),
      })),
      index,
    }
  }
  const game = ref(unpack(profile))
  const selected = computed(() => game.value.list[game.value.index])
  const personal = ref(Boolean(gameId && selected.value && profile.active))
  const controls = computed(() =>
    personal.value && selected.value ? selected.value.controls : standard.value,
  )
  function pack() {
    const { list, index } = game.value
    return {
      active: personal.value,
      ...list[index],
      index,
      others: list.filter((_, i) => i !== index),
    }
  }
  function choose(index) {
    if (personal.value && game.value.list[index]) game.value.index = index
  }
  function validName(name) {
    return (
      typeof name === 'string' &&
      name.trim().length > 0 &&
      name.trim().length <= 40 &&
      !game.value.list.some((p) => p.name.toLowerCase() === name.trim().toLowerCase())
    )
  }
  function copy(name) {
    if (!personal.value || !validName(name)) return
    const list = game.value.list
    game.value = {
      list: [...list, { name: name.trim(), controls: JSON.parse(JSON.stringify(controls.value)) }],
      index: list.length,
    }
  }
  function rename(name) {
    if (personal.value && validName(name)) selected.value.name = name.trim()
  }
  function remove() {
    if (!personal.value || !game.value.index) return
    game.value = { list: game.value.list.filter((_, i) => i !== game.value.index), index: 0 }
  }
  const layouts = { game, choose, copy, rename, remove, validName }

  let cloud,
    saving,
    changed = false,
    applying = false
  let pending = false
  async function upload() {
    if (!cloud || !changed || saving) return
    const profiles = { ...cloud, default: snapshot(standard.value) }
    if (gameId && selected.value) profiles[gameId] = pack()
    changed = false
    saving = true
    try {
      await auth.updateGamingPreferences({ controller_profiles: profiles })
      cloud = profiles
    } catch {
      pending = true
    } finally {
      saving = false
      if (changed) void upload()
    }
  }
  function applyProfiles(data) {
    cloud = data.controller_profiles || {}
    if (changed) return upload()
    applying = true
    try {
      if (cloud.default) standard.value = snapshot({ ...settings, ...cloud.default })
      const synced = gameId && cloud[gameId]
      if (synced?.controls) {
        game.value = unpack(synced)
        personal.value = Boolean(synced.active)
      }
    } finally {
      applying = false
    }
    if (gameId && (!cloud.default || (profile && !cloud[gameId]))) {
      changed = true
      void upload()
    }
  }
  if (!temporary && auth?.user?.guid && gameId) {
    auth
      .fetchGamingPreferences()
      .then(applyProfiles)
      .catch(() => {
        pending = true
      })
  }
  let timer
  function flush() {
    clearTimeout(timer)
    if (pending) changed = true
    void upload()
  }
  function selectProfile(enabled) {
    if (temporary || !gameId || enabled === personal.value) return
    // Read a fresh copy so nested positions never share references with the standard.
    if (!selected.value)
      game.value = { list: [{ name: '', controls: snapshot(readPreferences()) }], index: 0 }
    personal.value = enabled
  }

  watch(
    [personal, controls, game],
    ([active, value]) => {
      if (temporary) return
      const latest = readPreferences()
      if (!active) Object.assign(latest, value)
      if (gameId && selected.value) {
        latest.touchProfiles = {
          ...latest.touchProfiles,
          [gameId]: pack(),
        }
      }
      writePreferences(latest)
      if (auth && !applying) {
        changed = true
        clearTimeout(timer)
        timer = setTimeout(flush, 800)
      }
    },
    { deep: true, flush: 'sync' },
  )

  return { controls, personal, selectProfile, flush, applyProfiles, layouts }
}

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
  const selected = ref('')
  const grid = ref(false)
  const preview = ref(false)
  const history = ref([])
  const guide = ref(null)
  function remember() {
    // All layout edits replace whole entries, including nested key bindings.
    history.value.push({ ...draft.value })
    if (history.value.length > 50) history.value.shift()
  }
  function undo() {
    if (!history.value.length) return
    draft.value = history.value.pop()
    select(null)
  }
  function action(id, value) {
    if (!draft.value) return
    remember()
    if (!value) delete draft.value[id]
    else {
      const n = Object.keys(draft.value).filter((k) => k.startsWith('action-')).length
      draft.value[id] = {
        x: 0.32 + (n % 4) * 0.12,
        y: 0.5 + (Math.floor(n / 4) % 3) * 0.17,
        ...draft.value[id],
        ...value,
      }
    }
    select(null)
  }
  let selectedNode = null
  let anchor = null
  const size = computed({
    get: () => positions.value[selected.value]?.size ?? 100,
    set: (value) => {
      if (!draft.value || !selected.value || !Number.isFinite(value)) return
      if (!resizing) remember()
      resizing = true
      const key = selected.value
      draft.value[key] = {
        ...anchor,
        ...draft.value[key],
        size: Math.max(50, Math.min(200, value)),
      }
    },
  })
  let drag = null
  let resizing = false
  function endResize() {
    resizing = false
  }
  function togglePreview() {
    select(null)
    preview.value = !preview.value
  }
  function select(node, point) {
    guide.value = null
    endResize()
    selectedNode?.removeAttribute?.('data-selected')
    selectedNode = node
    selected.value = node?.dataset.move || ''
    selectedNode?.setAttribute?.('data-selected', '')
    anchor = point
    drag = null
  }

  function editLayout() {
    draft.value = { ...positions.value }
  }
  function finishLayout(save) {
    if (save && editing.value) controls.value.touchLayout = draft.value
    select(null)
    draft.value = null
    history.value = []
    preview.value = false
  }
  function resetLayout() {
    remember()
    draft.value = {}
    select(null)
  }
  function intercept(e) {
    if (
      !editing.value ||
      e.target.closest('.layout-tools') ||
      e.target.closest('[data-layout-tool]')
    )
      return
    if (preview.value && e.target.closest('.touch-pad')) return
    e.stopPropagation()
    e.preventDefault()
    if (preview.value) return
    if (e.type === 'pointerdown') {
      const node = e.target.closest('[data-move]')
      if (drag || !node) return
      const point = gameDrag(node, e)
      select(node, point(e))
      const box = node.getBoundingClientRect()
      const host = node.offsetParent.getBoundingClientRect()
      const outer = e.currentTarget.getBoundingClientRect?.() || host
      drag = { id: e.pointerId, key: node.dataset.move, point, box, host, outer }
      e.currentTarget.setPointerCapture(e.pointerId)
    } else if (drag && drag.id === e.pointerId) {
      if (e.type === 'pointermove') {
        if (!drag.changed) remember()
        drag.changed = true
        const point = drag.point(e)
        if (grid.value) {
          const { box, host, outer } = drag
          const snap = (axis, dimension, edge) => {
            const travel = Math.max(1, host[dimension] - box[dimension])
            const offset = host[edge] - outer[edge] + box[dimension] / 2
            const middle = outer[dimension] / 2
            const delta = offset + travel * point[axis] - middle
            const target = middle + Math.round(delta / 24) * 24
            point[axis] = Math.min(1, Math.max(0, (target - offset) / travel))
            return offset + point[axis] * travel
          }
          guide.value = { x: snap('x', 'width', 'left'), y: snap('y', 'height', 'top') }
        }
        draft.value[drag.key] = { ...draft.value[drag.key], ...point }
      } else {
        guide.value = null
        drag = null
      }
    }
  }

  return {
    editing,
    grid,
    guide,
    preview,
    togglePreview,
    undo,
    canUndo: computed(() => history.value.length > 0),
    action,
    endResize,
    positions,
    selected,
    size,
    editLayout,
    finishLayout,
    resetLayout,
    intercept,
  }
}

// The phone-only view uses the same touch controls, sizing and gestures as video.
export function touchGamepadOptions(controls, editing, preview) {
  return {
    preview,
    gcdSeconds: controls.gcdSeconds,
    fade: controls.touchFade && !editing,
    leftControl: controls.leftControl,
    movementSpeed: controls.movementSpeed,
    rightControl: controls.rightControl,
    speed: controls.cameraSpeed,
    lockLeft: controls.lockLeft,
    lockRight: controls.lockRight,
    lockRadius: controls.lockRadius,
    style: {
      opacity: editing && !preview ? 1 : controls.touchOpacity / 100,
      '--pad-scale': controls.touchScale / 100,
      '--pad-inset': controls.touchInset + 'px',
    },
  }
}
