import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { desktopNavigation } from 'src/platform/desktop/shell'
import { useRouter } from 'vue-router'
import { isDesktopApp } from 'src/platform/runtime'
import {
  navigationRoot,
  neighbour,
  padReader,
  remoteAction,
  targets,
} from 'src/shared/navigation/tvNavigation'

// Screen size is an explicit choice. Navigation follows the last input method.
const navigating = ref(false)
const active = ref(false),
  focusId = ref(null),
  pads = ref(0),
  isSupported = ref(false)
const suppressed = ref(false)
const explicit = new Map(),
  historyFocus = new Map()
let elements = new Map(),
  current = null,
  root = null,
  returnFocus = null,
  pending = null
let desktop,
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
function releaseNavigation() {
  if (!navigating.value) return
  navigating.value = false
  clearFocus()
  focusId.value = returnFocus = pending = null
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
  if (navigating.value && !blocked()) {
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
      const focused =
        !current &&
        !pending &&
        valid.find((item) => elements.get(item.id) === document.activeElement)
      const target = desired || focused || preferred || valid[0]
      waitingForContent = !preferred && scope === document && !desired
      if (target && elements.get(target.id) === current && !desired) return items
      if (desired) pending = null
      if (target) highlight(target.id, Boolean(desired))
      else clearFocus()
    }
  }
  return items
}
function reportLayout() {
  if (count && !blocked()) return discover()
}
function refresh() {
  if (!navigating.value || blocked()) return
  clearTimeout(resizeTimer)
  resizeTimer = setTimeout(() => {
    if (navigating.value && !blocked()) discover()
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
async function move(direction, steps = 1) {
  if (blocked()) return
  navigating.value = true
  const items = reportLayout()
  if (!items) return
  pending = null
  waitingForContent = false
  let id = focusId.value
  for (let i = 0; i < steps; i++) id = neighbour(items, id, direction)
  highlight(id)
}
async function activate() {
  if (blocked()) return
  navigating.value = true
  reportLayout()
  current?.click?.()
}
function setSuppressed(value) {
  suppressed.value = Boolean(value)
  if (value) {
    releaseNavigation()
    discardInput = true
    readPad = padReader()
  } else refresh()
}
async function setActive(value) {
  if (!isSupported.value) return
  const state = await desktop?.setActive(value).catch(() => null)
  active.value = state?.active ?? value
  document.body.classList.toggle('tv-mode', active.value)
  await nextTick()
  refresh()
}

async function dispatch(action, steps = 1) {
  if (blocked() || !count) return
  const portal = navigationRoot()
  const exit = action === 'escape' || action === 'back'
  if (portal !== document && portal.matches('.q-dialog__inner,.q-menu')) {
    if (exit) {
      const target = document.activeElement || document.body
      for (const type of ['keydown', 'keyup'])
        target.dispatchEvent(
          new KeyboardEvent(type, { key: 'Escape', code: 'Escape', keyCode: 27, bubbles: true }),
        )
      return
    }
  } else if (emit(action)) {
    if (['menu', 'search'].includes(action) && !document.querySelector('.native-playback')) {
      navigating.value = true
      refresh()
    }
    return
  }
  if (action === 'play' || action === 'toggle') {
    navigating.value = true
    reportLayout()
    if (current?.matches?.('.hero-btn-primary')) return activate()
    return current?.dispatchEvent?.(new CustomEvent('tv-play'))
  }
  if (directions.includes(action)) return move(action, steps)
  if (action === 'activate') return activate()
  if (exit) releaseNavigation()
}
function queue(action, steps) {
  const token = generation
  work = work.then(() => token === generation && dispatch(action, steps)).catch(() => {})
}
function keydown(event) {
  if (blocked()) return
  if (event.key === 'Tab') return releaseNavigation()
  const action = remoteAction(event)
  if (!action) return
  const editable = event.target?.closest?.('input,textarea,select,[contenteditable=true]')
  if (editable && !['escape', 'back'].includes(action)) return
  if (editable && event.key === 'Backspace') return
  if (!navigating.value) {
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
  if (busy || !shell()) return
  if (blocked() || !document.hasFocus()) {
    discardInput = true
    return
  }
  busy = true
  try {
    const token = generation
    const skip = discardInput
    discardInput = false
    let connected
    if (desktop) {
      // SDL returns standard button indices and axes. Never read a second
      // copy from WebKit while the native controller subsystem is active.
      connected = await desktop.pads()
    } else {
      try {
        connected = Array.from(navigator.getGamepads?.() || []).filter(
          (p) => p?.connected !== false && p?.mapping === 'standard',
        )
      } catch {
        connected = []
      }
    }
    if (token !== generation || blocked() || !document.hasFocus()) return
    if (Boolean(pads.value) !== Boolean(connected.length)) startPolling(connected.length)
    pads.value = connected.length
    const actions = readPad(connected, performance.now())
    if (!skip) for (const action of actions) queue(action)
  } finally {
    busy = false
  }
}
function startPolling(connected = pads.value) {
  clearInterval(timer)
  // The router can still be resolving a lazy layout on the first mount.
  timer = setInterval(poll, connected ? 40 : 90)
}
async function mount() {
  if (++count > 1) return
  const token = ++generation
  // Small touch screens have no sofa toggle, but a connected pad still works.
  const compact = navigator.maxTouchPoints > 0 && Math.min(screen.width, screen.height) < 600
  if (isDesktopApp()) {
    // Restoring the previous scale must never block the native controller reader.
    const controls = desktopNavigation()
    const [state, connected] = await Promise.all([
      controls.state().catch(() => null),
      controls.pads(),
    ])
    if (token !== generation) return
    desktop = controls
    pads.value = connected?.length ?? 0
    active.value = state?.active ?? false
  }
  isSupported.value = isDesktopApp() || !compact
  document.body.classList.toggle('tv-mode', active.value)
  document.addEventListener('keydown', keydown, true)
  document.addEventListener('pointerdown', releaseNavigation, true)
  window.addEventListener('resize', refresh)
  observer = new MutationObserver(refresh)
  observer.observe(document.body, { childList: true, subtree: true })
  startPolling()
  reportLayout()
}
function unmount() {
  if (--count > 0) return
  generation++
  clearInterval(timer)
  clearTimeout(resizeTimer)
  observer?.disconnect()
  desktop = null
  document.removeEventListener('keydown', keydown, true)
  document.removeEventListener('pointerdown', releaseNavigation, true)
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
  active.value = isSupported.value = suppressed.value = navigating.value = false
}
// Layouts handle their own controls before falling back to route history.
export function useControllerActions(handle) {
  const router = useRouter()
  function onAction(event) {
    if (event.defaultPrevented) return
    const action = event.detail
    if (handle(action, action === 'back' || action === 'escape')) event.preventDefault()
    else if (action === 'back' && router.currentRoute.value.path !== '/') {
      if (router.options.history.state.back) router.back()
      else router.replace('/')
      event.preventDefault()
    }
  }
  onMounted(() => document.addEventListener('streamarr-tv', onAction))
  onBeforeUnmount(() => document.removeEventListener('streamarr-tv', onAction))
}

export function useCouchDrawer() {
  const leftDrawerOpen = ref(false)
  const toggleLeftDrawer = () => {
    leftDrawerOpen.value = !leftDrawerOpen.value
  }
  useControllerActions((action, exit) => {
    if (action === 'menu') toggleLeftDrawer()
    else if (exit && leftDrawerOpen.value && navigationRoot() !== document)
      leftDrawerOpen.value = false
    else return false
    return true
  })
  watch(leftDrawerOpen, () => nextTick(refresh))
  return { leftDrawerOpen, toggleLeftDrawer }
}

export function useCouchMode() {
  onMounted(mount)
  onBeforeUnmount(unmount)
  return {
    active,
    focusId,
    pads,
    navigating,
    isSupported,
    setSuppressed,
    suppressed,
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
