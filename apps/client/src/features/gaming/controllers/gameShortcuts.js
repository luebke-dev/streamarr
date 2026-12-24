import defaults from 'src/platform/desktop/shortcuts.json'

export const shortcutCodes = [
  ...Array.from('ABCDEFGHIJKLMNOPQRSTUVWXYZ', (c) => 'Key' + c),
  ...Array.from('0123456789', (c) => 'Digit' + c),
  'ArrowLeft',
  'ArrowRight',
  'ArrowUp',
  'ArrowDown',
  'Space',
  'PageUp',
  'PageDown',
  'Backspace',
]
function invert(entries) {
  return Object.fromEntries(Object.entries(entries).map(([key, value]) => [value, key]))
}

function bind(bindings, action, code) {
  if (!Object.hasOwn(bindings, action) || !shortcutCodes.includes(code)) return
  const other = Object.keys(bindings).find((key) => bindings[key] === code)
  if (other) bindings[other] = bindings[action]
  bindings[action] = code
}

// Preferences are keyed by action. Keyboard events and the native shell look up by code.
export function resolveShortcuts(saved) {
  const bindings = invert(defaults)
  for (const action of Object.keys(bindings)) bind(bindings, action, saved?.[action])
  return { bindings, byCode: invert(bindings) }
}

export function assignShortcut(saved, action, code) {
  const { bindings } = resolveShortcuts(saved)
  bind(bindings, action, code)
  return bindings
}
