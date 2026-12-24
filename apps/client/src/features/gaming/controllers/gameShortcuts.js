// Physical codes are shared by WebKit, SDL and the Wayland keyboard filter.
export const gameShortcuts = [
  ['controls', 'KeyM', 'Spielleiste und Mausfang', 'Toolbar and mouse capture'],
  ['picker', 'KeyP', 'Medien', 'Media'],
  ['mixer', 'KeyA', 'Lautstärke', 'Volume'],
  ['broadcast', 'KeyB', 'Übertragung', 'Broadcast'],
  ['stats', 'KeyS', 'Diagnose', 'Diagnostics'],
  ['fullscreen', 'KeyX', 'Vollbild', 'Fullscreen'],
  ['minimize', 'KeyD', 'Minimieren', 'Minimize'],
  ['exit', 'KeyQ', 'Verlassen', 'Leave'],
  ['pause', 'Space', 'Pause / Fortsetzen', 'Play / pause'],
  ['rewind', 'ArrowLeft', '10 s zurück', 'Back 10 s'],
  ['forward', 'ArrowRight', '10 s vor', 'Forward 10 s'],
  ['previous', 'PageUp', 'Vorherige Folge', 'Previous episode'],
  ['next', 'PageDown', 'Nächste Folge', 'Next episode'],
  ['skip', 'KeyI', 'Intro / Abspann überspringen', 'Skip intro / credits'],
  ['mute', 'KeyU', 'Medienton umschalten', 'Toggle media sound'],
  ['size', 'KeyV', 'Videogröße wechseln', 'Toggle video size'],
  ['close', 'Backspace', 'Medien schließen', 'Close media'],
]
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
export function shortcutMap(saved) {
  const map = Object.fromEntries(gameShortcuts.map(([action, code]) => [code, action]))
  for (const [action] of gameShortcuts) {
    const code = saved?.[action]
    if (!shortcutCodes.includes(code)) continue
    const old = Object.keys(map).find((key) => map[key] === action)
    const previous = map[code]
    delete map[old]
    if (previous) map[old] = previous
    map[code] = action
  }
  return map
}
export function assignShortcut(saved, action, code) {
  const map = shortcutMap(saved)
  const result = Object.fromEntries(Object.entries(map).map(([k, v]) => [v, k]))
  if (map[code]) result[map[code]] = result[action]
  result[action] = code
  return result
}
