import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { isDesktopApp } from 'src/utils/desktopPlatform'
import { navigationRoot, neighbour, padReader, remoteAction, targets } from 'src/utils/tvNavigation'

// Shared by the toolbar, lists and the game player. Exactly one input reader.
const active = ref(false),
  focusId = ref(null),
  pads = ref(0),
  isSupported = ref(false)
const fullscreen = ref(false),
  suppressed = ref(false)
const explicit = new Map(),
  historyFocus = new Map()
let elements = new Map(),
  current = null,
  root = null,
  returnFocus = null,
  pending = null
let invoke,
  unlisten,
  observer,
  timer,
  resizeTimer,
  busy = false,
  count = 0,
  generation = 0
let readPad = padReader()
let waitingForContent = false
let discardInput = false
let route = '',
  work = Promise.resolve()
const directions = ['left', 'right', 'up', 'down']
const shell = () => document.querySelector('[data-tv-shell]')
const blocked = () =>
  suppressed.value || document.hidden || Boolean(document.querySelector('[data-tv-game]'))
const emit = (action) =>
  !document.dispatchEvent(new CustomEvent('streamarr-tv', { detail: action, cancelable: true }))

function clearFocus() {
  current?.removeAttribute?.('data-tv-focus')
  current = null
}
function highlight(id, scroll = true) {
  const el = elements.get(id)
  if (!el?.isConnected) return
  clearFocus()
  current = el
  focusId.value = id
  el.setAttribute?.('data-tv-focus', '')
  if (el.tabIndex < 0 && !el.hasAttribute?.('tabindex')) el.setAttribute?.('tabindex', '-1')
  el.focus?.({ preventScroll: true })
  if (scroll) el.scrollIntoView?.({ block: 'nearest', inline: 'nearest', behavior: 'instant' })
}
function discover() {
  const scope = navigationRoot()
  if (scope !== root) {
    if (root === document) returnFocus = focusId.value
    if (scope === document && returnFocus) pending = returnFocus
    root = scope
    clearFocus()
  }
  elements = targets(scope)
  if (scope === document) for (const [id, el] of explicit) elements.set(id, el)
  const items = []
  for (const [id, el] of elements) {
    if (!el?.isConnected) continue
    const rect = el.getBoundingClientRect?.()
    if (!rect || rect.width <= 0 || rect.height <= 0) continue
    items.push({
      id,
      x: rect.left,
      y: rect.top,
      width: rect.width,
      height: rect.height,
      decorative: el.dataset?.couchDecorative === 'true',
    })
  }
  if (active.value && !blocked()) {
    const valid = items.filter((item) => !item.decorative)
    const desired = valid.find((item) => item.id === pending)
    if (desired || waitingForContent || !valid.some((item) => elements.get(item.id) === current)) {
      const preferred =
        valid.find((item) =>
          elements
            .get(item.id)
            .matches?.('[data-tv-default], .hero-btn-primary, [data-test="native-toggle-pause"]'),
        ) ||
        valid.find((item) => elements.get(item.id).matches?.('[data-couch-item]')) ||
        valid.find((item) => elements.get(item.id).closest?.('.q-page-container'))
      const target = desired || preferred || valid[0]
      waitingForContent = !preferred && scope === document && !desired
      if (target && elements.get(target.id) === current && !desired) return items
      if (desired) pending = null
      if (target) highlight(target.id, Boolean(desired))
      else clearFocus()
    }
  }
  return items
}
async function reportLayout() {
  if (!isSupported.value || blocked()) return
  const items = discover()
  if (invoke) await invoke('set_couch_layout', { items, focusId: focusId.value })
  return items
}
function refresh() {
  if (!active.value || blocked()) return
  clearTimeout(resizeTimer)
  resizeTimer = setTimeout(() => {
    if (active.value && !blocked()) discover()
  }, 60)
}
function onRoute(key) {
  if (route && focusId.value && root === document) {
    historyFocus.set(route, focusId.value)
    if (historyFocus.size > 40) historyFocus.delete(historyFocus.keys().next().value)
  }
  route = key
  returnFocus = null
  waitingForContent = true
  pending = historyFocus.get(key)
  focusId.value = null
  clearFocus()
  refresh()
}
function effect(value) {
  if (!active.value || blocked()) return
  if (value?.kind === 'focus') highlight(value.id)
  if (value?.kind === 'activate') elements.get(value.id)?.click?.()
}
async function move(direction, steps = 1) {
  if (!active.value || blocked()) return
  const items = await reportLayout()
  if (!items) return
  pending = null
  waitingForContent = false
  if (invoke) return effect(await invoke('couch_move', { direction, steps }))
  let id = focusId.value
  for (let i = 0; i < steps; i++) id = neighbour(items, id, direction)
  highlight(id)
}
async function activate() {
  if (!active.value || blocked()) return
  await reportLayout()
  if (invoke) return effect(await invoke('couch_intent', { intent: 'activate' }))
  current?.click?.()
}
async function setFullscreen(value) {
  if (!invoke) return null
  const result = await invoke('couch_set_fullscreen', { fullscreen: value }).catch(() => null)
  if (result?.kind !== 'failed') fullscreen.value = result?.fullscreen ?? value
  return result
}
function setSuppressed(value) {
  suppressed.value = Boolean(value)
  if (value) {
    clearFocus()
    discardInput = true
    readPad = padReader()
  } else refresh()
}
async function setActive(value, expand = true) {
  if (!isSupported.value) return
  const state = await invoke?.('set_couch_mode', { active: value })
  active.value = state?.active ?? value
  document.body.classList.toggle('tv-mode', active.value)
  if (active.value) {
    await nextTick()
    await reportLayout()
    if (expand) await setFullscreen(true)
  } else {
    if (current === document.activeElement) current.blur()
    clearFocus()
    focusId.value = null
    if (expand || fullscreen.value) await setFullscreen(false)
  }
  startPolling()
}
async function dispatch(action, steps = 1) {
  if (blocked() || !count) return
  if (!active.value && document.querySelector('.native-playback') && emit(action)) return
  if (!active.value && action === 'back') return emit(action)
  if (!active.value) {
    if (['toggle', 'pause', 'play', 'stop', 'rewind', 'forward'].includes(action))
      return emit(action)
    await setActive(true, false)
    if (action === 'activate' || directions.includes(action)) return
  }
  if (emit(action)) return
  if (action === 'play' || action === 'toggle') {
    if (current?.matches?.('.hero-btn-primary')) return activate()
    return current?.dispatchEvent?.(new CustomEvent('tv-play'))
  }
  if (directions.includes(action)) return move(action, steps)
  if (action === 'activate') return activate()
  if (action === 'escape' || action === 'back') return setActive(false)
}
function queue(action, steps) {
  const token = generation
  work = work.then(() => token === generation && dispatch(action, steps)).catch(() => {})
}
function keydown(event) {
  if (blocked()) return
  const action = remoteAction(event)
  if (!action) return
  const editable = event.target?.closest?.('input,textarea,select,[contenteditable=true]')
  if (editable && !['escape', 'back'].includes(action)) return
  if (editable && event.key === 'Backspace') return
  if (!active.value) {
    if (!shell() || ['escape', 'activate'].includes(action)) return
    if (action === 'back' && event.key === 'Backspace') return
    if (directions.includes(action) && !event.target.matches?.('body,html,[data-tv-focus]')) return
    if (
      ['toggle', 'play', 'pause', 'stop', 'forward', 'rewind'].includes(action) &&
      !document.querySelector('.native-playback,.player-wrapper')
    )
      return
  }
  if (event.key === 'Escape' && document.querySelector('.q-menu,.q-dialog__inner')) return
  event.preventDefault()
  event.stopImmediatePropagation()
  if (!event.repeat || directions.includes(action)) queue(action)
}
async function poll() {
  if (busy || (!active.value && !shell())) return
  if (blocked() || (shell() && !document.hasFocus())) {
    discardInput = true
    return
  }
  busy = true
  try {
    let connected = []
    try {
      connected = Array.from(navigator.getGamepads?.() || []).filter(
        (p) => p?.connected !== false && p?.mapping === 'standard',
      )
    } catch {
      /* restricted iframe */
    }
    const actions = readPad(connected, performance.now())
    const skip = discardInput
    discardInput = false
    if (!invoke || connected.length) pads.value = connected.length
    if (invoke) {
      const intents = await invoke('couch_pad_input', {
        nowMs: Math.round(performance.now()),
      }).catch(() => [])
      // Drain native events even with WebKit gamepads so no stale inputs replay.
      if (!connected.length && !skip && !blocked())
        for (const item of intents || []) {
          if (item.action !== 'nothing')
            queue(item.action === 'move' ? item.direction : item.action, item.steps)
        }
    }
    if (!skip) for (const action of actions) queue(action)
  } finally {
    busy = false
  }
}
function startPolling() {
  clearInterval(timer)
  if (active.value || shell()) timer = setInterval(poll, active.value ? 40 : 90)
}
async function mount() {
  if (++count > 1) return
  const token = ++generation
  // The shorter screen edge stays stable when a phone rotates. Keep TV
  // navigation available to remotes and large touch displays.
  if (
    !isDesktopApp() &&
    navigator.maxTouchPoints > 0 &&
    Math.min(window.screen.width, window.screen.height) < 600
  )
    return
  if (isDesktopApp()) {
    try {
      const core = await import('@tauri-apps/api/core')
      const events = await import('@tauri-apps/api/event')
      const state = await core.invoke('couch_state')
      const connected = await core.invoke('couch_pads').catch(() => [])
      const stop = await events.listen('couch-intent', (event) => effect(event.payload))
      if (token !== generation) {
        stop?.()
        return
      }
      invoke = core.invoke
      unlisten = stop
      pads.value = connected.length
      active.value = state.active
      focusId.value = state.focus
    } catch {
      if (!shell()) return
    }
  }
  if (token !== generation) return
  isSupported.value = true
  document.body.classList.toggle('tv-mode', active.value)
  document.addEventListener('keydown', keydown, true)
  window.addEventListener('resize', refresh)
  observer = new MutationObserver(refresh)
  observer.observe(document.body, { childList: true, subtree: true })
  startPolling()
  await reportLayout()
}
function unmount() {
  if (--count > 0) return
  generation++
  clearInterval(timer)
  clearTimeout(resizeTimer)
  observer?.disconnect()
  unlisten?.()
  invoke = unlisten = null
  document.removeEventListener('keydown', keydown, true)
  window.removeEventListener('resize', refresh)
  document.body.classList.remove('tv-mode')
  clearFocus()
  elements.clear()
  explicit.clear()
  historyFocus.clear()
  readPad = padReader()
  route = ''
  discardInput = waitingForContent = false
  root = returnFocus = pending = focusId.value = null
  active.value = isSupported.value = suppressed.value = fullscreen.value = false
}
export function useCouchMode() {
  onMounted(mount)
  onBeforeUnmount(unmount)
  return {
    active,
    focusId,
    pads,
    fullscreen,
    isSupported,
    setSuppressed,
    suppressed,
    setFullscreen,
    registerElement: (id, el) => (el ? explicit.set(id, el) : explicit.delete(id)),
    reportLayout,
    move,
    activate,
    setActive,
    toggle: () => setActive(!active.value),
    onRoute,
    refresh,
  }
}
