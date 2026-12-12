import { it, expect } from 'vitest'
import {
  defaults,
  gameLimits,
  gameHealth,
  displaySize,
  h264Size,
  videoRate,
  webVideoRate,
  streamSize,
  gameViewport,
} from 'src/utils/gamePreferences'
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
