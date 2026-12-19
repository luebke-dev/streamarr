export function playbackScenePath(id, guid, game = false) {
  const source = game ? 'game' : 'by-id'
  return `/api/devices/${source}/${encodeURIComponent(id)}/scene/${encodeURIComponent(guid)}`
}

export function sceneCell(position) {
  return Math.floor(position / 10)
}
