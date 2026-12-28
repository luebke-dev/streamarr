export function playbackScenePath(id, guid, game = false) {
  const source = game ? 'game' : 'by-id'
  return `/api/devices/${source}/${encodeURIComponent(id)}/scene/${encodeURIComponent(guid)}`
}

export function sceneCell(position, interval = 10) {
  return Math.floor(position / interval)
}

// The server always selects the frame. The cell just triggers a refresh.
export function scenePreviewPath(scene, settings, surface = 'card') {
  if (!scene || settings?.[surface] === 'off') return null
  const params = new URLSearchParams()
  if (settings?.[surface] !== 'still')
    params.set('cell', sceneCell(scene.position, settings?.interval))
  if (surface === 'hero') params.set('surface', surface)
  return scene.path + (params.size ? '?' + params : '')
}
