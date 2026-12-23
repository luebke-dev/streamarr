// W3C indices. Guide is reserved for the local toolbar on a physical pad.
export const padButtonNames = [
  'A',
  'B',
  'X',
  'Y',
  'LB',
  'RB',
  'LT',
  'RT',
  'View',
  'Menu',
  'L3',
  'R3',
  'Up',
  'Down',
  'Left',
  'Right',
  'Xbox',
]
export const padLabels = [...padButtonNames.slice(0, 12), '▲', '▼', '◀', '▶']
export const padCodes = padLabels.map((_, i) => 'Pad' + i)
export function isPad(code) {
  return padCodes.includes(code)
}
export const modifiers = ['ControlLeft', 'ShiftLeft', 'AltLeft']
export const actionCodes = [
  ...Array.from('1234567890', (c) => 'Digit' + c),
  'Space',
  'Tab',
  'Escape',
  'Enter',
  'Backspace',
  ...Array.from('ABCDEFGHIJKLMNOPQRSTUVWXYZ', (c) => 'Key' + c),
  ...Array.from({ length: 12 }, (_, i) => 'F' + (i + 1)),
  'ArrowUp',
  'ArrowDown',
  'ArrowLeft',
  'ArrowRight',
  'Insert',
  'Delete',
  'Home',
  'End',
  'PageUp',
  'PageDown',
  'Minus',
  'Equal',
  'BracketLeft',
  'BracketRight',
  'Semicolon',
  'Quote',
  'Backquote',
  'Backslash',
  'IntlBackslash',
  'Comma',
  'Period',
  'Slash',
  ...Array.from('0123456789', (c) => 'Numpad' + c),
  'NumpadAdd',
  'NumpadSubtract',
  'NumpadMultiply',
  'NumpadDivide',
  'NumpadEnter',
  'NumpadDecimal',
  ...modifiers,
  'AltRight',
  'ShiftRight',
  'ControlRight',
  'CapsLock',
]
export function keyLabel(code) {
  if (isPad(code)) return padLabels[padCodes.indexOf(code)]
  return (
    {
      ControlLeft: 'Ctrl',
      ShiftLeft: 'Shift',
      AltLeft: 'Alt',
      AltRight: 'AltGr',
      Escape: 'Esc',
      ArrowUp: '↑',
      ArrowDown: '↓',
      ArrowLeft: '←',
      ArrowRight: '→',
    }[code] || code.replace(/^(Digit|Key)/, '')
  )
}
export const triggerLeadMs = 60
export function isShoulder(code) {
  return ['Pad4', 'Pad5', 'Pad6', 'Pad7'].includes(code)
}
export function chord(entry) {
  if (!entry || (entry.mods != null && !Array.isArray(entry.mods))) return []
  if (isPad(entry.code)) {
    const codes = [...new Set([...(entry.mods || []), entry.code])]
    if (!codes.every(isPad)) return []
    // Shoulder buttons and triggers must be down before the action key.
    const priority = (code) => (isShoulder(code) ? 0 : 1)
    return codes.sort((a, b) => priority(a) - priority(b))
  }
  if (!actionCodes.includes(entry.code)) return []
  return [...modifiers.filter((m) => m !== entry.code && entry.mods?.includes(m)), entry.code]
}
export function caption(entry) {
  return entry.name || chord(entry).map(keyLabel).join('+')
}
export function actionEntries(layout) {
  return Object.entries(layout).filter(
    ([id, p]) =>
      id.startsWith('action-') &&
      Array.isArray(p?.items) &&
      p.items.length >= 1 &&
      p.items.length <= 12 &&
      p.items.every((item) => chord(item).length),
  )
}
export function sector(x, y, count) {
  if (Math.hypot(x, y) < 24) return -1
  return (Math.round((Math.atan2(x, -y) * count) / (Math.PI * 2)) + count) % count
}

export const minRepeat = 0.25
export const maxRepeat = 3600
export function repeatDelay(entry) {
  const seconds = entry?.repeatSeconds
  return Number.isFinite(seconds) && seconds >= minRepeat && seconds <= maxRepeat
    ? Math.round(seconds * 1000)
    : 0
}

export const actionIcons = [
  'sword',
  'sword-cross',
  'shield',
  'shield-plus',
  'bow-arrow',
  'axe',
  'spear',
  'target',
  'crosshairs-gps',
  'lightning-bolt',
  'fire',
  'snowflake',
  'water',
  'heart-plus',
  'heart-pulse',
  'bottle-tonic-plus',
  'flask',
  'horse',
  'run-fast',
  'jump-rope',
  'hand-back-right',
  'eye',
  'bag-personal',
  'map',
  'compass',
  'clock-outline',
  'timer-outline',
  'repeat',
  'cog',
  'star',
  'skull',
  'paw',
  'magic-staff',
  'auto-fix',
  'castle',
  'crown',
  'leaf',
  'flash',
]
export function isWheel(action) {
  return action.items.length > 1 && !action.script
}
