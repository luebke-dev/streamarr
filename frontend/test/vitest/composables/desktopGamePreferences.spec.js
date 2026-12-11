import { it, expect } from 'vitest'
import { defaults, videoRate, streamSize, gameViewport } from 'src/utils/gamePreferences'
it('sets ultrawide and 1440p video rates in kbit/s', () => {
  expect(videoRate(defaults, { width: 5120, height: 1440 })).toBe(72000)
  expect(videoRate({ ...defaults, fps: 30 }, { width: 2560, height: 1440 })).toBe(20000)
  expect(videoRate({ ...defaults, bitrate: 45 }, { width: 3840, height: 2160 })).toBe(45000)
  expect(streamSize({ ...defaults, resolution: '5120x1440' }, {})).toEqual({
    width: 5120,
    height: 1440,
  })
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
