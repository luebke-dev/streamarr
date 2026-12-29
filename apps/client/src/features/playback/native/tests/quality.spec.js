import { describe, it, expect, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import { getMediaStreams } from 'src/features/playback/usePlay'
import { useNativeQuality } from 'src/features/playback/native/useNativeQuality'
import { useGameQuality } from 'src/features/gaming/streaming/useGameQuality'
import { adaptVideo } from 'src/features/gaming/streaming/gameAdaptation'
import {
  defaults,
  gameQualityKey,
  gameProfile,
  readPreferences,
  writePreferences,
} from 'src/features/gaming/sessions/gamePreferences'

vi.mock('src/features/playback/usePlay', () => ({
  getMediaStreams: vi.fn(),
}))
vi.mock('src/platform/capabilities', () => ({
  getCodecCapabilities: async () => ({ max_resolution: '1080p' }),
}))

describe('playback quality', () => {
  it('discards late results after a reset even for the same episode', async () => {
    const player = useNativeQuality({ currentItem: ref('episode'), canRecover: () => true })
    let finish
    getMediaStreams.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const pending = player.loadServerQualities()
    player.resetQuality()
    const source = { source: 'file', height: 1080, is_current: true }
    const level = { source: 'transcode', height: 720, is_available: true }
    getMediaStreams.mockResolvedValueOnce({ quality_options: [source, level] })
    await player.loadServerQualities()
    finish({ quality_options: [] })
    await pending
    expect(player.recoveryHeight()).toBe(720)
    player.selectQuality(1)
    expect(player.recoveryHeight()).toBeUndefined()
    expect(player.adaptiveHeight.value).toBe(0)
  })

  it('clears manual power saving when charging begins', async () => {
    const scope = effectScope()
    const applyQuality = vi.fn()
    const stats = ref(null)
    const game = scope.run(() => {
      const q = useGameQuality({
        saved: defaults,
        android: true,
        props: {},
        player: () => ({ applyQuality }),
      })
      q.trackStreamQuality(stats, ref(false))
      return q
    })
    try {
      game.toggleSaving()
      expect(game.forceSaving.value).toBe(true)
      stats.value = { charging: true, network: 'wifi' }
      await nextTick()
      expect(game.forceSaving.value).toBe(false)
      expect(game.batteryTime.value).toBe('')
    } finally {
      scope.stop()
    }
  })

  it('uses the frame budget at 120 Hz and never builds recovery credit in background', () => {
    const sample = {
      report: { decode: 13, fps: 72 },
      quality: { fps: 120, bitrate: 24 },
      native: true,
      progressing: true,
      loss: 0,
      target: 24,
    }
    const state = { bad: 0, healthy: 2, pressure: 4, stable: 0, targetFps: 120, scaleIndex: 0 }
    expect(adaptVideo(sample, state).targetFps).toBe(90)
    expect(adaptVideo({ ...sample, report: { decode: 4, fps: 24 } }, state).strained).toBe(false)
    expect(adaptVideo({ ...sample, hidden: true, report: {} }, state).healthy).toBe(0)
  })
  it('restores full resolution even if the decoder cannot return to 120 FPS yet', () => {
    const sample = {
      report: { decode: 13, fps: 72 },
      quality: { fps: 120, bitrate: 69, dynamicResolution: true },
      native: true,
      progressing: true,
      loss: 0,
      target: 69,
    }
    let state = { bad: 0, healthy: 0, pressure: 0, stable: 0, targetFps: 90, scaleIndex: 1 }
    for (let i = 0; i < 12; i++) state = adaptVideo(sample, state)
    expect(state).toMatchObject({ targetFps: 90, scaleIndex: 0 })
  })
  it('reduces high frame rates before scaling and ignores hidden-tab pressure', () => {
    const sample = {
      report: {},
      quality: { fps: 120, dynamicResolution: true },
      loss: 12,
      target: 20,
      native: true,
      progressing: true,
    }
    const state = { bad: 0, healthy: 0, pressure: 4, stable: 0, targetFps: 120, scaleIndex: 0 }
    expect(adaptVideo({ ...sample, hidden: true }, state)).toMatchObject({
      pressure: 0,
      targetFps: 120,
    })
    expect(adaptVideo(sample, state)).toMatchObject({ pressure: 0, targetFps: 90, scaleIndex: 0 })
    expect(adaptVideo(sample, { ...state, targetFps: 60 })).toMatchObject({
      targetFps: 60,
      scaleIndex: 1,
    })
  })
})

it('isolates per-game quality by account and inherits untouched networks', async () => {
  const scope = effectScope()
  const original = readPreferences()
  const key = gameQualityKey('a', 'game')
  const state = ref({ network: 'wifi' })
  try {
    writePreferences({ ...defaults, networkProfiles: { cellular: { fps: 30, bitrate: 8 } } })
    const player = { applyQuality: vi.fn() }
    const game = scope.run(() =>
      useGameQuality({
        desktop: true,
        saved: readPreferences(key),
        qualityScope: key,
        props: {
          get desktopState() {
            return state.value
          },
          launchResolution: '2560x1440',
        },
        player: () => player,
      }),
    )
    game.changeQualityScope(true)
    game.quality.value.fps = 120
    game.changeAdaptation()
    expect(gameProfile(readPreferences(key), 'wifi').fps).toBe(120)
    expect(readPreferences(key).resolution).toBe('2560x1440')
    for (const other of [gameQualityKey('b', 'game'), gameQualityKey('a', 'second'), undefined]) {
      expect(gameProfile(readPreferences(other), 'wifi').fps).toBe(60)
      expect(readPreferences(other).resolution).toBe('auto')
    }
    state.value.network = 'cellular'
    await nextTick()
    expect(game.quality.value.fps).toBe(30)
    state.value.network = 'wifi'
    await nextTick()
    expect(game.quality.value.fps).toBe(120)
    game.changeQualityScope(false)
    expect(game.quality.value.fps).toBe(60)
    expect(readPreferences(key).resolution).toBe('auto')
  } finally {
    scope.stop()
    writePreferences(original)
  }
})
