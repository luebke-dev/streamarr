const key = 'streamarr.desktop.game.v1'
export const defaults = {
  resolution: 'auto',
  touchMode: 'pad',
  touchLayout: {},
  gameVolume: 100,
  pipGameVolume: 100,
  pipVideoVolume: 100,
  touchScale: 100,
  touchOpacity: 90,
  touchInset: 0,
  lockLeft: true,
  lockRight: true,
  lockRadius: 150,
  fps: 60,
  bitrate: 0,
  codec: 'auto',
  decoder: 'auto',
  fullscreen: true,
  vsync: true,
  pacing: false,
  latency: 35,
  packetSize: 1200,
  audioChannels: 2,
  muteUnfocused: false,
  backgroundPad: false,
  rumble: true,
  rumbleStrength: 100,
  energySaver: false,
  mobileLimit: 0,
  hiddenTools: [],
  controllers: 1,
  swapFace: false,
  padMouse: true,
  relative: false,
  swapMouse: false,
  reverseScroll: false,
  grabKeyboard: false,
  keepAwake: true,
  stats: false,
  linear: true,
  warnings: true,
  mouseSpeed: 1,
  deadzone: 0.15,
}
export function readPreferences() {
  try {
    return { ...defaults, ...JSON.parse(localStorage.getItem(key) || '{}') }
  } catch {
    return { ...defaults }
  }
}
export function writePreferences(settings) {
  localStorage.setItem(key, JSON.stringify(settings))
}
// Share the physical screen size and limits between launch, resize and settings.
export function displaySize() {
  if (typeof window === 'undefined') return { width: 1280, height: 720 }
  const dpr = window.devicePixelRatio || 1
  const w = (window.screen?.width || window.innerWidth) * dpr
  const h = (window.screen?.height || window.innerHeight) * dpr
  const scale = Math.min(1, 5120 / w, 2160 / h)
  const even = (value) => Math.max(64, 2 * Math.round((value * scale) / 2))
  return { width: even(w), height: even(h) }
}

// LightRays retains the requested compositor size, but scales the encoded
// H.264 frames to an even height when the encoder width limit is reached.
export function h264Size({ width, height }) {
  if (width <= 4096) return { width, height }
  return { width: 4096, height: 2 * Math.floor((height * 4096) / width / 2) }
}

export function streamSize(settings, display) {
  const match = /^(\d+)x(\d+)$/.exec(settings.resolution)
  if (match) return { width: Number(match[1]), height: Number(match[2]) }
  return display
}
// WebRTC currently negotiates H.264 on browser and Android. Desktop codec
// preferences must not double the rate for a stream without 4:4:4 chroma.
export function webVideoRate(settings, display) {
  return videoRate({ ...settings, codec: 'h264' }, h264Size(display))
}

export function videoRate(settings, { width, height }) {
  if (settings.bitrate > 0) return Math.round(settings.bitrate * 1000)
  const rates = [
    [230400, 1],
    [409920, 2],
    [921600, 5],
    [2073600, 10],
    [3686400, 20],
    [8294400, 40],
  ]
  const area = width * height
  let factor = 40
  for (const [i, [pixels, mbps]] of rates.entries()) {
    if (area > pixels) continue
    const [prev, base] = rates[Math.max(0, i - 1)]
    factor = i === 0 ? mbps : base + ((area - prev) * (mbps - base)) / (pixels - prev)
    break
  }
  const time = settings.fps <= 60 ? settings.fps / 30 : 2 * Math.sqrt(settings.fps / 60)
  if (settings.codec === 'hevc444') factor *= 2
  return Math.min(150000, Math.max(1000, Math.round(factor * time) * 1000))
}

export function hasTouchGameControls() {
  return navigator.maxTouchPoints > 0 && window.matchMedia('(pointer: coarse)').matches
}

// Keep the encoder in landscape when launching before rotating the phone.
export function gameViewport(width, height, header, touch) {
  if (!touch) return [width, height - header]
  return [Math.max(width, height), Math.min(width, height)]
}

export function gameLimits(settings, device = {}) {
  const saving = !!(
    settings.energySaver &&
    (device.hot ||
      device.powerSave ||
      (device.phone != null && device.phone <= 20 && !device.charging))
  )
  const mobile = device.cellular && settings.mobileLimit > 0
  return {
    ...settings,
    saving,
    fps: saving ? Math.min(settings.fps, 30) : settings.fps,
    bitrate: Math.min(
      settings.bitrate,
      saving ? 8 : Infinity,
      mobile ? settings.mobileLimit : Infinity,
    ),
  }
}

export function gameHealth(stats) {
  if (!stats?.frames && !stats?.fps) return 'waitingStats'
  if (stats.loss >= 2 || stats.rtt > 80 || stats.jitter > 30 || stats.decodeTime > 33)
    return 'qualityPoor'
  if (stats.loss >= 0.5 || stats.rtt > 40 || stats.jitter > 15 || stats.decodeTime > 16)
    return 'qualityFair'
  return 'qualityGood'
}
