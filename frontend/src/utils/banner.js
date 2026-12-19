const colors = new Map([
  ['info', 'info'],
  ['warning', 'warning'],
  ['error', 'negative'],
  ['success', 'positive'],
])

export function getTypeColor(type) {
  return colors.get(type) || 'info'
}
