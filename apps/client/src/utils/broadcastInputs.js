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
          // A hard maximum excludes fixed-rate webcams before WebKit asks for permission.
          frameRate: { ideal: 15 },
        },
      }
}

// WebKit suspends muted video outside the viewport, including the detached
// video that feeds the facecam canvas. Keep the stream strictly video-only.
export function playFacecam(video, stream) {
  if (stream.getAudioTracks().length) throw new Error('Unexpected facecam audio')
  video.muted = false
  video.playsInline = true
  video.srcObject = stream
  return video.play()
}
