const key = 'streamarr.desktop.broadcastInputs.v1'
export function broadcastInputs() {
  try {
    return JSON.parse(localStorage.getItem(key)) || {}
  } catch {
    return {}
  }
}
export function selectBroadcastInput(kind, id) {
  localStorage.setItem(key, JSON.stringify({ ...broadcastInputs(), [kind]: id }))
}
export function broadcastConstraints(kind, id = broadcastInputs()[kind]) {
  const device = id ? { deviceId: { exact: id } } : {}
  return kind === 'mic'
    ? {
        audio: { ...device, echoCancellation: true, noiseSuppression: true, channelCount: 1 },
        video: false,
      }
    : {
        audio: false,
        video: {
          ...device,
          facingMode: { ideal: 'user' },
          width: { ideal: 640 },
          height: { ideal: 360 },
          frameRate: { ideal: 15, max: 20 },
        },
      }
}
