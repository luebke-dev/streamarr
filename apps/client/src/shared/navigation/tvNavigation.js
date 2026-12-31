const textControls = [
  'input:not([type])',
  'input[type="text"]',
  'input[type="search"]',
  'input[type="email"]',
  'input[type="password"]',
  'input[type="url"]',
  'input[type="tel"]',
  'input[type="number"]',
  'textarea',
].join(',')

function editableField(control) {
  const field = control?.matches?.('.q-field')
    ? control.querySelector(textControls)
    : control?.matches?.(textControls) && control
  if (!field || field.disabled || field.readOnly || field.closest('[data-tv-keyboard]')) return null
  return field
}

// A opens a select as usual. X can type a filter into an editable QSelect.
export function textField(control) {
  const field = editableField(control)
  return field?.closest('.q-select,[role="combobox"]') ? null : field
}

export function selectFilter(control) {
  const field = editableField(control)
  return field?.matches('.q-select input[type="search"]') ? field : null
}

// The active Quasar portal owns navigation until it closes.
const controls = [
  '[data-couch-item]',
  'button',
  'a[href]',
  '[role="button"]',
  '[role="tab"]',
  '[role="menuitem"]',
  '[role="switch"]',
  '[role="checkbox"]',
  '[role="radio"]',
  '[role="slider"]:not([aria-readonly="true"])',
  '[role="menuitemcheckbox"]',
  '[role="menuitemradio"]',
  '[role="option"]',
  '.q-item--clickable',
  '.q-field:not(.q-field--disabled):not(.q-field--readonly)',
  textControls,
  '.list-result-card',
  '.platform-card.cursor-pointer',
].join(',')

export function navigationRoot() {
  return (
    [...document.querySelectorAll('.q-dialog__inner, .q-menu')]
      .reverse()
      .find((el) => el.getClientRects().length && !el.closest('[aria-hidden="true"]')) ||
    document.querySelector('.q-drawer--mobile [data-tv-drawer="inline"]') ||
    document
  )
}

export function targets(root = navigationRoot(), selector = controls) {
  const seen = new Map()
  const results = new Map()
  for (const el of root.querySelectorAll(selector)) {
    if (
      el.closest(
        '[hidden],[inert],[aria-hidden="true"],[aria-disabled="true"],.disabled,.q-drawer--hidden',
      ) ||
      el.matches(
        ':disabled,.q-tab--disabled,[readonly],[data-tv-keyboard] input,[data-tv-keyboard] textarea',
      ) ||
      el.parentElement?.closest('.poster-card,.platform-item,.q-field')
    )
      continue
    if (root === document && el.closest('.q-drawer') && !el.closest('[data-tv-drawer="inline"]'))
      continue
    if (el.getBoundingClientRect().width <= 0 || getComputedStyle(el).visibility === 'hidden')
      continue
    const base =
      el.dataset.couchItem ||
      el.getAttribute('href') ||
      el.getAttribute('aria-label') ||
      el.getAttribute('data-test') ||
      el.textContent.trim().slice(0, 80) ||
      String(el.className)
    const count = seen.get(base) || 0
    seen.set(base, count + 1)
    results.set(count ? base + '#' + count : base, el)
  }
  return results
}

// Match the desktop focus grid's center distance and cross-axis penalty.
export function neighbour(items, id, direction) {
  const origin = items.find((item) => item.id === id)
  if (!origin) return items.find((item) => !item.decorative)?.id
  const vertical = direction === 'up' || direction === 'down'
  const sign = direction === 'left' || direction === 'up' ? -1 : 1
  let best = Infinity,
    next = id
  for (const item of items) {
    if (item.decorative) continue
    const dx = item.x - origin.x + (item.width - origin.width) / 2
    const dy = item.y - origin.y + (item.height - origin.height) / 2
    const distance = sign * (vertical ? dy : dx)
    const cross = Math.abs(vertical ? dx : dy)
    if (cross > 2 * distance) continue
    const score = distance + 3 * cross
    if (distance > 1 && score < best) {
      best = score
      next = item.id
    }
  }
  return next
}

export function remoteAction(event) {
  if (event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented) return
  const keys = {
    ArrowUp: 'up',
    ArrowDown: 'down',
    ArrowLeft: 'left',
    ArrowRight: 'right',
    Enter: 'activate',
    Select: 'activate',
    OK: 'activate',
    Accept: 'activate',
    Backspace: 'back',
    BrowserBack: 'back',
    GoBack: 'back',
    Back: 'back',
    Escape: 'escape',
    ContextMenu: 'menu',
    Menu: 'menu',
    BrowserSearch: 'search',
    Search: 'search',
    MediaPlayPause: 'toggle',
    MediaPlay: 'play',
    MediaPause: 'pause',
    MediaStop: 'stop',
    MediaRewind: 'rewind',
    MediaFastForward: 'forward',
  }
  return (
    keys[event.key] ||
    {
      13: 'activate',
      37: 'left',
      38: 'up',
      39: 'right',
      40: 'down',
      461: 'back',
      10009: 'back',
      179: 'toggle',
      413: 'stop',
      415: 'play',
      19: 'pause',
      412: 'rewind',
      417: 'forward',
    }[event.keyCode]
  )
}

// A trigger has to be released before it can switch episodes again. The desktop
// reader exposes SDL axes, browsers report the value on standard buttons 6/7.
function trigger(pad, side, held) {
  const button = pad.buttons[6 + side]
  const value = pad.triggers?.[side] ?? button?.value ?? Number(button === true || button?.pressed)
  return value >= (held ? 0.25 : 0.65)
}

// Only continuous adjustments repeat. Keep button state across focus changes.
export function padReader() {
  const previous = new Map()
  return (pads, now, shortcuts = false) => {
    const actions = []
    const live = new Set()
    for (const pad of pads) {
      if (!pad || pad.connected === false || pad.mapping !== 'standard') continue
      live.add(pad.index)
      const held = previous.get(pad.index) || new Map()
      previous.set(pad.index, held)
      const pressed = (i) => pad.buttons[i] === true || pad.buttons[i]?.pressed
      const x = pad.axes[0] || 0,
        y = pad.axes[1] || 0
      const horizontal = Math.abs(x) > Math.abs(y)
      const inputs = {
        up: pressed(12) || (!horizontal && y < -0.55),
        down: pressed(13) || (!horizontal && y > 0.55),
        left: pressed(14) || (horizontal && x < -0.55),
        right: pressed(15) || (horizontal && x > 0.55),
        activate: pressed(0),
        play: pressed(2),
        back: pressed(1),
        search: pressed(3),
        menu: pressed(9),
        leftBumper: pressed(4),
        rightBumper: pressed(5),
        leftTrigger: trigger(pad, 0, held.has('leftTrigger')),
        rightTrigger: trigger(pad, 1, held.has('rightTrigger')),
        volumeUp: pad.axes[3] < -0.55,
        volumeDown: pad.axes[3] > 0.55,
        view: pressed(8),
      }
      for (const [key, down] of Object.entries(inputs)) {
        if (!down) {
          held.delete(key)
          continue
        }
        if (held.has(key) && now < held.get(key)) continue
        const volume = key === 'volumeUp' || key === 'volumeDown'
        const repeat = volume || ['up', 'down', 'right', 'left'].includes(key)
        held.set(key, repeat ? now + (held.has(key) ? 120 : 370) : Infinity)
        if (key === 'leftTrigger' || key === 'rightTrigger') {
          if (!shortcuts || (inputs.leftTrigger && inputs.rightTrigger)) continue
        } else if (!shortcuts && (volume || key === 'view')) continue
        actions.push(key)
      }
    }
    for (const id of previous.keys()) if (!live.has(id)) previous.delete(id)
    return actions
  }
}
