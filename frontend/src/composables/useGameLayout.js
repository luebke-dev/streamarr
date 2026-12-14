import { computed, ref, watch } from 'vue'
import { readPreferences, writePreferences } from 'src/utils/gamePreferences'

const controlKeys = [
  'touchMode',
  'touchLayout',
  'lockLeft',
  'lockRight',
  'lockRadius',
  'touchScale',
  'touchOpacity',
  'touchInset',
  'mouseSpeed',
  'relative',
  'swapMouse',
  'reverseScroll',
  'deadzone',
  'swapFace',
  'padMouse',
]

// Only controller settings belong to a profile. Encoder settings and audio stay device-wide.
function snapshot(settings) {
  return Object.fromEntries(controlKeys.map((key) => [key, settings[key]]))
}

export function useGameControlProfile(gameId, auth) {
  const settings = readPreferences()
  const profile = settings.touchProfiles?.[gameId]
  const standard = ref(snapshot(settings))
  const custom = ref(profile?.controls ? snapshot({ ...settings, ...profile.controls }) : null)
  const personal = ref(Boolean(gameId && custom.value && profile.active))
  const controls = computed(() => (personal.value ? custom.value : standard.value))

  let cloud,
    saving,
    changed = false,
    applying = false
  let pending = false
  async function upload() {
    if (!cloud || !changed || saving) return
    const profiles = { ...cloud, default: snapshot(standard.value) }
    if (gameId && custom.value)
      profiles[gameId] = { active: personal.value, controls: snapshot(custom.value) }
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
        custom.value = snapshot({ ...standard.value, ...synced.controls })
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
  if (auth?.user?.guid && gameId) {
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
    if (!gameId || enabled === personal.value) return
    // Read a fresh copy so nested positions never share references with the standard.
    if (!custom.value) custom.value = snapshot(readPreferences())
    personal.value = enabled
  }

  watch(
    [personal, controls],
    ([active, value]) => {
      const latest = readPreferences()
      if (!active) Object.assign(latest, value)
      if (gameId && custom.value) {
        latest.touchProfiles = {
          ...latest.touchProfiles,
          [gameId]: { active, controls: custom.value },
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

  return { controls, personal, selectProfile, flush, applyProfiles }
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

  function editLayout() {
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
    selected,
    size,
    editLayout,
    finishLayout,
    resetLayout,
    intercept,
  }
}
