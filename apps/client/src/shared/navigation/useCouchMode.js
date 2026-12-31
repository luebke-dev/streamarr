import { nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { desktopPads } from 'src/platform/desktop/shell'
import { useRouter } from 'vue-router'
import { isDesktopApp } from 'src/platform/runtime'
import { sliderEdit } from './controllerSlider'
import { controllerHints } from './controllerHints'
import {
  navigationRoot,
  neighbour,
  padReader,
  remoteAction,
  selectFilter,
  targets,
  textField,
} from 'src/shared/navigation/tvNavigation'

// Screen size is an explicit choice. Navigation follows the last input method.
const scaleKey = 'streamarr:couch-mode'
const navigating = ref(false)
const active = ref(false),
  focusId = ref(null),
  pads = ref(0),
  isSupported = ref(false)
const suppressed = ref(false)
const keyboard = shallowRef(null)
const explicit = new Map(),
  historyFocus = new Map()
let elements = new Map(),
  current = null,
  root = null,
  returnFocus = new WeakMap(),
  pending = null
let observer,
  timer,
  resizeTimer,
  busy = false,
  count = 0,
  generation = 0
let readPad = padReader()
const slider = sliderEdit()
const hints = controllerHints()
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

// Shortcut layers reuse this reader. Dialogs, text input and games keep priority.
let shortcuts = null
let shortcutPads = null
export function useGamepadShortcuts(binding) {
  onMounted(() => {
    shortcutPads?.close()
    shortcutPads = binding.listenPads?.(poll) ?? null
    shortcuts = binding
    hints.hide()
  })
  watch(binding.enabled, () => hints.hide())
  onBeforeUnmount(() => {
    if (shortcuts === binding) {
      shortcutPads?.close()
      shortcutPads = null
      shortcuts = null
      hints.hide()
    }
  })
}

function activeShortcuts() {
  return shortcuts?.enabled() ? shortcuts : null
}

function clearFocus() {
  slider.finish()
  current?.removeAttribute?.('data-tv-focus')
  current = null
}
function releaseNavigation() {
  hints.hide()
  if (!navigating.value) return
  navigating.value = false
  clearFocus()
  focusId.value = pending = null
  returnFocus = new WeakMap()
}
function highlight(id, scroll = true) {
  const el = elements.get(id)
  if (!el?.isConnected) return
  clearFocus()
  current = el
  focusId.value = id
  el.setAttribute?.('data-tv-focus', '')
  if (el.tabIndex < 0 && !el.hasAttribute?.('tabindex')) el.setAttribute?.('tabindex', '-1')
  // Moving focus from a select's search input back to its label clears its filter.
  if (!el.matches?.('.q-field') || !el.contains(document.activeElement))
    el.focus?.({ preventScroll: true })
  if (scroll) el.scrollIntoView?.({ block: 'nearest', inline: 'nearest', behavior: 'instant' })
}
function discover() {
  const scope = navigationRoot()
  if (scope !== root) {
    // A keyboard can open above an existing dialog. Restore each layer separately.
    if (root && current) returnFocus.set(root, focusId.value)
    if (returnFocus.has(scope)) {
      pending = returnFocus.get(scope)
      returnFocus.delete(scope)
    }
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
    const targetRow = controllerReturnTarget()
    // Occurrence numbers can change while duplicate titles in earlier rows
    // are still offscreen. Prefer the actual card in its original row.
    const desired = valid.find(({ id }) => {
      if (!targetRow?.row || !targetRow.item) return id === pending
      const el = elements.get(id)
      return el.dataset?.couchItem === targetRow.item && rowOf(el) === targetRow.row
    })
    // The label of a mounted control can change while it stays focused.
    const selected = valid.find((item) => elements.get(item.id) === current)
    if (selected) focusId.value = selected.id
    if (desired || waitingForContent || !selected) {
      const preferred =
        valid.find((item) =>
          elements.get(item.id).matches?.('[data-tv-default], .hero-btn-primary'),
        ) ||
        valid.find((item) => elements.get(item.id).matches?.('[data-couch-item]')) ||
        valid.find((item) => elements.get(item.id).closest?.('.q-page-container'))
      const focused =
        !current &&
        !pending &&
        valid.find(({ id }) => {
          const el = elements.get(id)
          return (
            el === document.activeElement ||
            (el.matches?.('.q-field') && el.contains(document.activeElement))
          )
        })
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
    if (navigating.value && !blocked()) {
      discover()
      hints.update(current, activeShortcuts())
    }
  }, 60)
}
function rowOf(element) {
  return element?.closest?.('[data-tv-row]')?.dataset.tvRow
}

function onRoute(key) {
  if (route && focusId.value && root === document) {
    historyFocus.set(route, {
      id: focusId.value,
      row: rowOf(current),
      item: current?.dataset?.couchItem,
    })
    if (historyFocus.size > 40) historyFocus.delete(historyFocus.keys().next().value)
  }
  route = key
  returnFocus = new WeakMap()
  keyboard.value = null
  waitingForContent = true
  pending = historyFocus.get(key)?.id
  focusId.value = null
  clearFocus()
  refresh()
}

// Reveal only the deferred row and card needed to restore gamepad focus.
export function controllerReturnTarget() {
  if (!navigating.value || !pending || root !== document) return
  const saved = historyFocus.get(route)
  if (pending === saved?.id) return saved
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
  if (slider.handle('activate', current, root)) return
  const field = textField(current)
  if (field) {
    keyboard.value = { field }
    return
  }
  current?.click?.()
}
function setSuppressed(value) {
  suppressed.value = Boolean(value)
  if (value) {
    keyboard.value = null
    releaseNavigation()
    discardInput = true
    readPad = padReader()
  } else refresh()
}
async function setActive(value) {
  if (!isSupported.value) return
  active.value = value
  try {
    if (value) localStorage.setItem(scaleKey, '1')
    else localStorage.removeItem(scaleKey)
  } catch {
    // The chosen scale still works for the open page if storage is blocked.
  }
  document.body.classList.toggle('tv-mode', active.value)
  await nextTick()
  refresh()
}

async function dispatch(action, gamepad) {
  if (blocked() || !count) return
  const portal = navigationRoot()
  const exit = action === 'escape' || action === 'back'
  if (keyboard.value) {
    if (exit) {
      keyboard.value = null
      return
    }
    const keys = portal.querySelector('[data-tv-keyboard]')
    if (!keys) return
    if (!directions.includes(action) && action !== 'activate') {
      keys.querySelector(`[data-tv-action="${action}"]`)?.click()
      return
    }
  }
  const binding = gamepad && portal === document && activeShortcuts()
  if (binding) {
    clearFocus()
    navigating.value = false
    return binding.handle(action)
  }
  if (action !== 'activate' && slider.handle(action, current, portal)) return
  if (action === 'leftBumper' || action === 'rightBumper') {
    if (portal !== document) return
    if (emit(action)) {
      navigating.value = true
      refresh()
      return
    }
    action = action === 'leftBumper' ? 'rewind' : 'forward'
  }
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
    if (['menu', 'search'].includes(action) && !activeShortcuts()) {
      navigating.value = true
      refresh()
    }
    return
  }
  if (action === 'play' || action === 'toggle') {
    navigating.value = true
    reportLayout()
    const field = action === 'play' && selectFilter(current)
    if (field) {
      keyboard.value = { field }
      return
    }
    if (current?.matches?.('.hero-btn-primary')) return activate()
    return current?.dispatchEvent?.(new CustomEvent('tv-play'))
  }
  if (directions.includes(action)) return move(action)
  if (action === 'activate') return activate()
  if (exit) releaseNavigation()
}
function queue(action, gamepad = false) {
  const token = generation
  work = work
    .then(async () => {
      if (token !== generation) return
      await dispatch(action, gamepad)
      if (token === generation && !blocked()) hints.update(current, activeShortcuts())
    })
    .catch(() => {})
}
function keydown(event) {
  if (blocked()) return
  // The non-bubbling keys sent directly to a slider must reach Quasar.
  if (!event.bubbles && event.target?.matches?.('[role="slider"]')) return
  if (event.isTrusted) hints.hide()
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
  if (busy) return
  if (!shell() || blocked() || !document.hasFocus()) {
    if (!discardInput) activeShortcuts()?.reset()
    hints.hide()
    discardInput = true
    return
  }
  busy = true
  try {
    const token = generation
    const skip = discardInput
    discardInput = false
    let connected
    if (shortcutPads) {
      connected = shortcutPads.read()
    } else if (isDesktopApp()) {
      // SDL returns standard button indices and axes. Never read a second
      // copy from WebKit while the native controller subsystem is active.
      connected = await desktopPads()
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
    if (pads.value && !connected.length) {
      slider.finish()
      activeShortcuts()?.reset()
      hints.hide()
    }
    pads.value = connected.length
    const actions = readPad(connected, performance.now(), !!activeShortcuts())
    if (!skip && actions.length) {
      hints.wake(activeShortcuts() ? 3000 : undefined)
      for (const action of actions) queue(action, true)
    }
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
  // The size preference is independent of controller navigation.
  const compact = navigator.maxTouchPoints > 0 && Math.min(screen.width, screen.height) < 600
  isSupported.value = isDesktopApp() || !compact
  try {
    active.value = isSupported.value && localStorage.getItem(scaleKey) === '1'
  } catch {
    active.value = false
  }
  document.body.classList.toggle('tv-mode', active.value)
  if (isDesktopApp()) {
    const connected = await desktopPads()
    if (token !== generation) return
    pads.value = connected?.length ?? 0
  }
  document.addEventListener('keydown', keydown, true)
  document.addEventListener('pointerdown', releaseNavigation, true)
  document.addEventListener('pointermove', hints.hide, true)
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
  document.removeEventListener('keydown', keydown, true)
  document.removeEventListener('pointerdown', releaseNavigation, true)
  document.removeEventListener('pointermove', hints.hide, true)
  hints.hide()
  window.removeEventListener('resize', refresh)
  document.body.classList.remove('tv-mode')
  clearFocus()
  elements.clear()
  explicit.clear()
  historyFocus.clear()
  readPad = padReader()
  route = ''
  discardInput = waitingForContent = false
  root = pending = focusId.value = keyboard.value = null
  returnFocus = new WeakMap()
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
    keyboard,
    hints: hints.state,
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
    onRoute,
    refresh,
  }
}
