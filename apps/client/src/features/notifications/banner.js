const colors = new Map([
  ['info', 'info'],
  ['warning', 'warning'],
  ['error', 'negative'],
  ['success', 'positive'],
])

export function getTypeColor(type) {
  return colors.get(type) || 'info'
}

const icons = new Map([
  ['info', 'mdi-information'],
  ['warning', 'mdi-alert'],
  ['error', 'mdi-alert-circle'],
  ['success', 'mdi-check-circle'],
])
export function getBannerIcon(type) {
  return icons.get(type) || 'mdi-information'
}
