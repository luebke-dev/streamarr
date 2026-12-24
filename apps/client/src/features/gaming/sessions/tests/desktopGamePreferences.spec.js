import { it, expect } from 'vitest'
import {
  defaults,
  gameLimits,
  gameProfile,
  gameSourceFps,
  gameHealth,
  createGameWarning,
  gameNotices,
  displaySize,
  h264Size,
  videoRate,
  webVideoRate,
  streamSize,
  matchGameDisplay,
  gameViewport,
} from 'src/features/gaming/sessions/gamePreferences'
it('launches a half-width 16:9 game instead of squeezing the ultrawide stream', () => {
  const display = { width: 5120, height: 1440 }
  expect(streamSize({ resolution: 'side-by-side' }, display)).toEqual({ width: 2560, height: 1440 })
  expect(streamSize({ resolution: 'auto' }, display)).toEqual(display)
  expect(matchGameDisplay(display, { resolution: 'side-by-side' })).toEqual({
    width: 2560,
    height: 1440,
  })
  expect(matchGameDisplay(display, { resolution: '1920x1080' })).toEqual(display)
})

it('sets ultrawide and 1440p video rates in kbit/s', () => {
  expect(videoRate(defaults, { width: 5120, height: 1440 })).toBe(72000)
  expect(videoRate({ ...defaults, fps: 30 }, { width: 2560, height: 1440 })).toBe(20000)
  expect(videoRate({ ...defaults, bitrate: 45 }, { width: 3840, height: 2160 })).toBe(45000)
  expect(streamSize({ ...defaults, resolution: '5120x1440' }, {})).toEqual({
    width: 5120,
    height: 1440,
  })
})

it('uses encoded H.264 dimensions for web and mobile without inheriting desktop chroma', () => {
  const size = { width: 5120, height: 1440 }
  expect(webVideoRate({ ...defaults, codec: 'hevc444' }, size)).toBe(49000)
  expect(webVideoRate({ ...defaults, bitrate: 25 }, size)).toBe(25000)
  expect(webVideoRate(defaults, { width: 1920, height: 1080 })).toBe(20000)
})

it('scales automatic 4:4:4 bitrate within the server limit', () => {
  const size = { width: 5120, height: 1440 }
  const full = { ...defaults, codec: 'hevc444' }
  expect(videoRate(full, size)).toBe(144000)
  expect(videoRate({ ...full, fps: 120 }, size)).toBe(150000)
  expect(videoRate({ ...full, bitrate: 85 }, size)).toBe(85000)
})

it('starts touch streams in landscape while reserving desktop header space', () => {
  expect(gameViewport(524, 1166, 50, true)).toEqual([1166, 524])
  expect(gameViewport(1166, 524, 50, true)).toEqual([1166, 524])
  expect(gameViewport(1440, 900, 50, false)).toEqual([1440, 850])
})

it('shows the encoded H.264 size without reducing the requested game resolution', () => {
  const size = { width: 5120, height: 1440 }
  expect(h264Size(size)).toEqual({ width: 4096, height: 1152 })
  expect(size.width).toBe(5120)
  expect(h264Size({ width: 5120, height: 1442 }).height).toBe(1152)
  expect(h264Size({ width: 3440, height: 1440 }).width).toBe(3440)
})

it('uses even physical pixels in the automatic desktop preset', () => {
  const size = displaySize()
  expect(size.width % 2).toBe(0)
  expect(size.height % 2).toBe(0)
  expect(size.width).toBeLessThanOrEqual(5120)
  expect(size.height).toBeLessThanOrEqual(2160)
})

it('applies temporary limits without changing device preferences', () => {
  const base = { ...defaults, bitrate: 35, mobileLimit: 5, energySaver: true }
  expect(gameLimits(base, { phone: 20, charging: true })).toMatchObject({ fps: 60, bitrate: 35 })
  expect(gameLimits(base, { phone: 20, charging: false })).toMatchObject({ fps: 30, bitrate: 8 })
  expect(gameLimits(base, { cellular: true })).toMatchObject({ fps: 60, bitrate: 5 })
  expect(gameLimits(base, { hot: true, cellular: true })).toMatchObject({ fps: 30, bitrate: 5 })
  expect(gameLimits({ ...base, bitrate: 3, fps: 24 }, { powerSave: true })).toMatchObject({
    fps: 24,
    bitrate: 3,
  })
  expect(gameLimits(base, {})).toMatchObject({ fps: 60, bitrate: 35 })
  expect(gameLimits({ ...base, energySaver: false }, { hot: true })).toMatchObject({
    fps: 60,
    bitrate: 35,
  })
})
it('grades the current stream only after video arrives', () => {
  expect(gameHealth({})).toBe('waitingStats')
  expect(gameHealth({ fps: 60, rtt: '12', loss: 0 })).toBe('qualityGood')
  expect(gameHealth({ fps: 60, jitter: '18' })).toBe('qualityFair')
  expect(gameHealth({ fps: 60, loss: 2 })).toBe('qualityPoor')
  expect(gameHealth({ fps: 60, decodeTime: '34' })).toBe('qualityPoor')
})

it('filters spikes, holds through brief recovery and resets when disconnected', () => {
  const sample = createGameWarning()
  const good = { fps: 60 }
  const poor = { fps: 60, loss: 2.45 }
  expect(sample(poor)).toBeNull()
  expect(sample(good)).toBeNull()
  expect(sample(poor)).toBeNull()
  expect(sample(poor)).toMatchObject({ key: 'streamLoss', value: '2.5' })
  expect(sample(good)).toBeTruthy()
  expect(sample(good)).toBeTruthy()
  expect(sample(good)).toBeNull()
  expect(sample({ frames: 2, loss: 10, jitter: 50 }).key).toBe('streamLoss')
  expect(sample({ frames: 2, loss: 20, stalled: true }).key).toBe('streamStalled')
  expect(sample(null)).toBeNull()
  expect(sample(poor)).toBeNull()
})

it.each([
  [{ rtt: '95' }, 'streamLatency'],
  [{ jitter: 33 }, 'streamJitter'],
  [{ decodeTime: '38.0' }, 'streamDecode'],
  [{ hot: true }, 'tooHot'],
])('identifies sustained stream problems %j', (values, key) => {
  const sample = createGameWarning()
  expect(sample(values)).toBeNull()
  expect(sample({ ...values, fps: 30 })).toBeNull()
  expect(sample({ ...values, fps: 30 }).key).toBe(key)
})

it('measures sustained FPS drops against the real baseline and respects the cap', () => {
  const sample = createGameWarning()
  for (let i = 0; i < 10; i++) expect(sample({ fps: 30 })).toBeNull()
  expect(sample({ fps: 15 }, 15)).toBeNull()
  expect(sample({ fps: 12 })).toBeNull()
  expect(sample({ fps: 12 })).toMatchObject({ key: 'streamFps', value: 12 })
})

it('requires a bandwidth estimate and ignores static scenes', () => {
  const sample = createGameWarning()
  const quiet = { fps: 60, target: 20, mbps: '0.1' }
  expect(sample(quiet)).toBeNull()
  expect(sample(quiet)).toBeNull()
  const healthy = {
    ...quiet,
    target: 60,
    availableMbps: 41.3,
    mbps: '21.2',
    rtt: 3,
    decodeTime: 35,
  }
  expect(sample(healthy)).toBeNull()
  expect(sample(healthy)).toBeNull()
  const stale = { ...healthy, availableMbps: 6.8, mbps: '29.9', loss: 0.6 }
  expect(sample(stale)).toBeNull()
  expect(sample(stale)).toBeNull()
  const low = { ...quiet, mbps: '6.5', availableMbps: 7.5, loss: 1 }
  expect(sample(low)).toBeNull()
  expect(sample(low)).toMatchObject({ key: 'streamBandwidth', value: '7.5' })
})

it('reports real transport, battery and controller transitions only once', () => {
  const start = { pad: true, network: 'wifi', phone: 12, charging: true, battery: null }
  expect(gameNotices(start)).toEqual([])
  const low = { ...start, battery: 0, charging: false, network: 'cellular' }
  expect(gameNotices(low, start).map((n) => n.key)).toEqual([
    'streamCellular',
    'streamPadBattery',
    'streamPhoneBattery',
  ])
  expect(gameNotices(low, low)).toEqual([])
  expect(gameNotices({ ...start, pad: false }, low).map((n) => n.key)).toEqual([
    'streamPadLost',
    'streamWifi',
  ])
})

it('separates Android rate and FPS limits without resizing on handoff', () => {
  const prefs = { ...defaults, bitrate: 58, mobileLimit: 7 }
  expect(gameProfile(prefs, 'cellular').bitrate).toBe(7)
  expect(gameProfile(prefs, 'wifi').bitrate).toBe(58)
  prefs.networkProfiles = {
    cellular: { bitrate: 6, fps: 30, adaptive: false },
    wifi: { bitrate: 42, fps: 90, adaptive: true },
  }
  expect(gameProfile(prefs, 'cellular')).toEqual(prefs.networkProfiles.cellular)
  expect(gameProfile(prefs, 'wifi')).toEqual(prefs.networkProfiles.wifi)
  expect(gameSourceFps(prefs)).toBe(90)
  expect(gameSourceFps({ ...prefs, fps: 144 })).toBe(120)
})

it('bounds adaptive Android FPS by heat, power and battery without raising the selected cap', () => {
  const base = { fps: 120, bitrate: 58, adaptive: true, dynamicResolution: true }
  const fps = (device, settings = {}) => gameLimits({ ...base, ...settings }, device).fps
  expect(fps({})).toBe(120)
  expect(fps({ warm: true })).toBe(90)
  expect(fps({ hot: true, warm: true, charging: true })).toBe(60)
  expect(fps({ phone: 30 })).toBe(90)
  expect(fps({ phone: 20 })).toBe(60)
  expect(fps({ phone: 10, charging: true })).toBe(120)
  expect(fps({ powerSave: true })).toBe(60)
  expect(fps({ hot: true }, { energySaver: true })).toBe(30)
  expect(fps({ phone: 10 }, { fps: 45 })).toBe(45)
  expect(fps({ warm: true }, { adaptive: false })).toBe(120)
  expect(fps({ warm: true }, { dynamicResolution: false })).toBe(120)
})
