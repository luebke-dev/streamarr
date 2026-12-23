const key = 'streamarr.desktop.game.v1'
export const gameCommands = ['play_game', 'park_game', 'game_media', 'game_input']
export const gameResolutions = ['1280x720', '1920x1080', '2560x1440', '3840x2160', '5120x1440']
export function gameResolutionValues({ desktop = false, android = false } = {}) {
  const sizes = [...gameResolutions]
  if (desktop) sizes.splice(3, 0, '2560x1600', '3440x1440')
  return ['auto', ...(android ? [] : ['side-by-side']), ...sizes]
}
export function gameResolutionOptions(t, device) {
  return gameResolutionValues(device).map((value) => {
    if (value === 'auto') return { value, label: t('playPage.automatic') }
    if (value === 'side-by-side') {
      const { width, height } = streamSize({ resolution: value }, displaySize())
      return { value, label: t('playPage.sideBySide') + ' · ' + width + ' × ' + height }
    }
    return { value, label: value.replace('x', ' × ') }
  })
}

export const pacingModes = ['fast', 'balanced', 'smooth']
export const touchFields = [
  { key: 'lockRadius', min: 110, max: 220, step: 5 },
  { key: 'touchScale', min: 65, max: 100 },
  { key: 'touchOpacity', min: 20, max: 100 },
  { key: 'touchInset', min: 0, max: 64 },
]
export function gameToolbarKeys(android) {
  return [
    'gameIdentity',
    'gameKeyboard',
    'gameTrackpad',
    'gameClock',
    'fpsPing',
    'gameBitrate',
    ...(android ? ['gameBattery'] : []),
  ]
}

export function gameProfilePatch(settings, network, profile) {
  return network
    ? { networkProfiles: { ...settings.networkProfiles, [network]: profile } }
    : profile
}

export const defaults = {
  framePacing: 'balanced',
  resolution: 'auto',
  touchMode: 'pad',
  touchLayout: {},
  gcdSeconds: 0,
  gameVolume: 100,
  pipGameVolume: 100,
  pipVideoVolume: 100,
  touchScale: 100,
  touchFade: true,
  touchLens: true,
  touchOpacity: 90,
  touchInset: 0,
  lockLeft: true,
  lockRight: true,
  leftControl: 'stick',
  movementSpeed: 1,
  rightControl: 'stick',
  cameraSpeed: 1,
  lockRadius: 150,
  fps: 60,
  bitrate: 0,
  codec: 'auto',
  decoder: 'auto',
  fullscreen: true,
  vsync: true,
  adaptive: true,
  latency: 35,
  packetSize: 1200,
  audioChannels: 2,
  muteUnfocused: false,
  backgroundPad: false,
  rumble: true,
  rumbleStrength: 100,
  energySaver: false,
  playMinutes: 0,
  mobileLimit: 0,
  hiddenTools: [],
  controllers: 1,
  swapFace: false,
  relative: true,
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
// Keep controller layouts and capture permissions out of per-title quality overrides.
export function gameQualityKey(user, game) {
  return user && game ? JSON.stringify([user, game]) : ''
}
export function gameQualitySettings(settings, scope) {
  const local = scope && settings.gameQuality?.[scope]
  if (!local) return settings
  const result = { ...settings }
  for (const field of ['resolution', 'framePacing', 'fps', 'bitrate', 'adaptive']) {
    if (local[field] != null) result[field] = local[field]
  }
  result.networkProfiles = { ...settings.networkProfiles, ...local.networkProfiles }
  return result
}
export function readPreferences(scope) {
  try {
    return gameQualitySettings({ ...defaults, ...JSON.parse(localStorage.getItem(key) || '{}') }, scope)
  } catch {
    return { ...defaults }
  }
}
export function writePreferences(settings) {
  localStorage.setItem(key, JSON.stringify(settings))
}
// Only encoder settings change on a handoff. The compositor keeps its size and rate.
export function gameProfile(settings, network) {
  const mobile = network === 'cellular'
  const saved = settings.networkProfiles?.[network]
  return {
    fps: saved?.fps ?? settings.fps,
    bitrate:
      saved?.bitrate ??
      (mobile
        ? Math.min(settings.mobileLimit || 12, settings.bitrate || Infinity)
        : settings.bitrate),
    adaptive: saved?.adaptive ?? settings.adaptive !== false,
  }
}

// These are initial rates only. The profile bitrate remains the user ceiling.
export function gameStartRate({ frequency, ethernet, network } = {}, remote = false) {
  if (remote || network === 'cellular') return 8
  if (ethernet || network === 'ethernet') return 60
  if (frequency >= 5925) return 50
  if (frequency >= 4900) return 35
  if (frequency >= 2400 && frequency < 2500) return 15
  return undefined
}

export function gameSourceFps(settings) {
  return Math.min(
    120,
    Math.max(
      60,
      settings.fps,
      gameProfile(settings, 'wifi').fps,
      gameProfile(settings, 'cellular').fps,
    ),
  )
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

// A manual re-match normally follows the whole viewport. In split mode the
// game occupies just the left pane, including when rejoining an older session.
export function matchGameDisplay(display, settings = readPreferences()) {
  return settings.resolution === 'side-by-side' ? streamSize(settings, display) : display
}

export function streamSize(settings, display) {
  if (settings.resolution === 'side-by-side') {
    // Match the two 16:9 panes at launch. Encoders need even dimensions.
    const units = Math.max(4, Math.floor(Math.min(display.width / 32, display.height / 9) / 2) * 2)
    return { width: units * 16, height: units * 9 }
  }
  const match = /^(\d+)x(\d+)$/.exec(settings.resolution)
  if (match) return { width: Number(match[1]), height: Number(match[2]) }
  return display
}
// Use the H.264 fallback budget before WebRTC negotiation. Desktop codec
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

// Only estimate from continuous, unplugged gameplay. Keep raw samples local.
export function gameBatteryBudget() {
  let samples = []
  let previous, goal, minutes
  let elapsed = 0
  let constrained = false
  return ({ phone, chargeUah, charging, estimatedMinutes }, target, now = performance.now()) => {
    const gap = now - previous
    previous = now
    if (goal !== target) {
      goal = target
      elapsed = 0
      constrained = false
    } else if (gap > 0 && gap <= 5000) elapsed += gap
    const remaining = Math.max(0, goal - elapsed / 60000)
    if (charging || !(phone > 0 && phone <= 100) || gap > 5000 || gap < 0) {
      samples = []
      minutes = undefined
      constrained = false
    }
    if (
      !charging &&
      phone > 0 &&
      phone <= 100 &&
      (!samples.length || now - samples.at(-1).now >= 5000)
    ) {
      samples.push({ now, phone, chargeUah })
      while (now - samples[0].now > 180000) samples.shift()
      const start = samples[0]
      const duration = (now - start.now) / 60000
      const used = start.chargeUah - chargeUah
      let estimate
      if (duration >= 1 && chargeUah > 0 && used > 0) estimate = (duration * chargeUah) / used
      else if (duration >= 2 && start.phone - phone >= 2)
        estimate = (duration * phone) / (start.phone - phone)
      minutes = estimate > 0 && estimate < 1440 ? Math.round(estimate) : undefined
    }
    // Leave 5 percentage points in reserve and avoid oscillating near the goal.
    const estimate = minutes ?? (!charging && estimatedMinutes > 0 ? estimatedMinutes : undefined)
    const usable = estimate * Math.max(0, 1 - 5 / phone)
    constrained = remaining > 0 && usable < remaining * (constrained ? 1.15 : 1)
    return { minutes: estimate, remaining: Math.ceil(remaining), constrained }
  }
}

export function gameLimits(settings, device = {}) {
  const low = device.phone != null && !device.charging && device.phone <= 20
  const batteryLimit = !device.charging && (device.powerSave || low)
  const saving = !!(
    settings.forceSaving ||
    (settings.energySaver && (device.hot || batteryLimit || (!device.charging && device.constrained)))
  )
  let fps = settings.fps
  if (saving) fps = Math.min(fps, 30)
  else if (settings.dynamicResolution && settings.adaptive) {
    if (device.hot || batteryLimit) fps = Math.min(fps, 60)
    else if (device.warm || (device.phone != null && !device.charging && device.phone <= 30))
      fps = Math.min(fps, 90)
  }
  const mobile = device.cellular && settings.mobileLimit > 0
  return {
    ...settings,
    saving,
    fps,
    bitrate: Math.min(
      settings.bitrate,
      saving ? 8 : Infinity,
      mobile ? settings.mobileLimit : Infinity,
    ),
  }
}

// In priority order. Reuse the same thresholds for the toolbar and live warnings.
function gameIssue(stats) {
  if (stats.stalled) return { key: 'streamStalled', icon: 'mdi-video-off-outline' }
  if (stats.loss >= 2)
    return { key: 'streamLoss', icon: 'mdi-signal-off', value: Number(stats.loss).toFixed(1) }
  // Android's link estimate can be far below the configured ceiling even
  // on a healthy WLAN. Require both demand and evidence of congestion.
  if (
    stats.availableMbps > 0 &&
    stats.availableMbps < stats.target * 0.7 &&
    stats.mbps >= stats.availableMbps * 0.75 &&
    stats.mbps <= stats.availableMbps * 1.2 &&
    (stats.loss >= 0.5 || stats.jitter > 15 || stats.rtt > 40)
  )
    return {
      key: 'streamBandwidth',
      icon: 'mdi-speedometer-slow',
      value: stats.availableMbps.toFixed(1),
    }
  if (stats.hot) return { key: 'tooHot', icon: 'mdi-thermometer-high' }
  if (stats.jitter > 30)
    return { key: 'streamJitter', icon: 'mdi-pulse', value: Math.round(stats.jitter) }
  if (stats.rtt > 80)
    return { key: 'streamLatency', icon: 'mdi-timer-outline', value: Math.round(stats.rtt) }
  if (stats.decodeTime > 33)
    return { key: 'streamDecode', icon: 'mdi-video-outline', value: Math.round(stats.decodeTime) }
  return null
}

export function gameHealth(stats) {
  if (!stats?.frames && !stats?.fps) return 'waitingStats'
  if (gameIssue(stats)) return 'qualityPoor'
  if (stats.loss >= 0.5 || stats.rtt > 40 || stats.jitter > 15 || stats.decodeTime > 16)
    return 'qualityFair'
  return 'qualityGood'
}

// One sample per stats report. Hold the last reading across isolated good
// reports so a fluctuating connection doesn't flash a banner every second.
export function createGameWarning() {
  let visible = null
  let previous = null
  let clear = 0
  let baseline = 0
  return (stats, fpsCap = 60) => {
    if (!stats?.frames && !stats?.fps) {
      baseline = 0
      previous = visible = null
      clear = 0
      return null
    }
    // Learn the actual delivered rate, including games capped below the
    // requested FPS. Don't flag a stable 30 FPS game on a 60 Hz stream.
    const fps = Number(stats.fps)
    const drop = fps > 0 && fps < Math.min(baseline, fpsCap) * 0.65
    if (fps > 0 && !drop) baseline = baseline ? baseline * 0.8 + fps * 0.2 : fps
    let issue = gameIssue(stats)
    // Hardware decoders can pipeline several frames. A high per-frame
    // latency alone need not interrupt the game if delivery stays smooth.
    if (issue?.key === 'streamDecode' && fps >= fpsCap * 0.95 && stats.decodeTime < 50) issue = null
    if (!issue && drop) issue = { key: 'streamFps', icon: 'mdi-chart-line', value: Math.round(fps) }
    if (!issue) {
      if (++clear >= 3) visible = null
    } else {
      clear = 0
      if (issue.key === previous || issue.key === visible?.key || stats.stalled || stats.loss >= 10)
        visible = issue
    }
    previous = issue?.key
    return visible
  }
}

// Short, edge-triggered notices share the same banner as persistent issues.
export function gameNotices(now, before) {
  const notices = []
  if (before?.pad && !now.pad)
    notices.push({ key: 'streamPadLost', icon: 'mdi-gamepad-variant-outline' })
  if (now.network && before?.network && now.network !== before.network)
    notices.push(
      now.network === 'cellular'
        ? { key: 'streamCellular', icon: 'mdi-signal-cellular-3' }
        : { key: 'streamWifi', icon: 'mdi-wifi' },
    )
  const low = (value) => Number.isFinite(value) && value >= 0 && value <= 15
  if (now.pad && low(now.battery) && (!before?.pad || !low(before.battery)))
    notices.push({
      key: 'streamPadBattery',
      icon: 'mdi-gamepad-variant-outline',
      value: now.battery,
    })
  if (!now.charging && low(now.phone) && (before?.charging || !low(before?.phone)))
    notices.push({ key: 'streamPhoneBattery', icon: 'mdi-battery-alert', value: now.phone })
  if (now.reduced && now.target > 0)
    notices.push({ key: 'streamReduced', icon: 'mdi-arrow-down-bold', value: now.target })
  return notices
}

export function twitchChatSeconds(userId) {
  const value = readPreferences().twitchChatSeconds?.[userId]
  return Number.isInteger(value) && value >= 3 && value <= 30 ? value : 8
}

export function saveTwitchChatSeconds(userId, seconds) {
  const prefs = readPreferences()
  writePreferences({
    ...prefs,
    twitchChatSeconds: { ...prefs.twitchChatSeconds, [userId]: seconds },
  })
}

export function twitchOptions(userId) {
  const options = readPreferences().twitchOptions?.[userId]
  const minutes = (value) => (Number.isInteger(value) ? Math.min(60, Math.max(1, value)) : 60)
  const gameMinutes = minutes(options?.gameMinutes)
  const startMode = options?.startMode ?? (options?.askStart === true ? 'ask' : 'no')
  return {
    gameMinutes,
    twitchMinutes: Math.min(gameMinutes, minutes(options?.twitchMinutes)),
    leaveMode: ['keep', 'stop'].includes(options?.leaveMode) ? options.leaveMode : 'ask',
    autoChat: options?.autoChat === true,
    facecamCutout: options?.facecamCutout !== false,
    startMode: ['yes', 'ask'].includes(startMode) ? startMode : 'no',
  }
}

export function saveTwitchOptions(userId, options) {
  if (!userId) return
  const prefs = readPreferences()
  writePreferences({
    ...prefs,
    twitchOptions: { ...prefs.twitchOptions, [userId]: options },
  })
}
