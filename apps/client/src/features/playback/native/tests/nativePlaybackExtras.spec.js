import { describe, it, expect } from 'vitest'
import {
  previewManifest,
  serverQualities,
  recoveryQuality,
  playbackExtras,
} from 'src/features/playback/native/nativePlaybackExtras'
import { transcodeResolution } from 'src/features/playback/controls/usePlayerControls'

describe('Android playback options', () => {
  it('only shows available server transcodes within device limits', () => {
    const level = { height: 720, source: 'transcode', is_available: true }
    expect(
      serverQualities(
        [
          level,
          { ...level, height: 1080 },
          { ...level, source: 'release' },
          { ...level, is_available: false },
        ],
        '720p',
      ),
    ).toEqual([level])
    expect(transcodeResolution(480)).toBe('854x480')
    expect(transcodeResolution(720)).toBe('1280x720')
  })
  it('rejects stale manifests and only forwards URLs for this session', () => {
    const url = '/api/stream/id/trickplay/sprite_000.webp?token=test'
    const manifest = {
      session_id: 'id',
      ready: true,
      sprites: [{ url }, { url: 'https://other.invalid/' }],
    }
    expect(previewManifest({ ...manifest, sprites: null }, 'id', 'https://test')).toBeNull()
    expect(previewManifest(manifest, 'old', 'https://test')).toBeNull()
    expect(previewManifest(manifest, 'id', 'https://test').urls).toEqual(['https://test' + url, ''])
  })
  it('describes the upcoming episode only when navigation is available', () => {
    const next = { guid: 'abc', title: 'Preview', season_number: 2, sequence_number: 3 }
    const options = (episode) => playbackExtras('item', '', null, [], 0, episode)
    expect(options(next).nextTitle).toBe('S2E3 · Preview')
    expect(options(null).nextTitle).toBe('')
  })
})

it('only steps down to a lower available quality in auto mode', () => {
  const options = [{ height: 480 }, { height: 1080 }, { height: 720 }]
  expect(recoveryQuality(options, 0, 1080)).toEqual({ height: 720 })
  expect(recoveryQuality(options, 0, 720)).toEqual({ height: 480 })
  expect(recoveryQuality(options, 0, 480)).toBeNull()
  expect(recoveryQuality(options, 0, 0)).toBeNull()
  expect(recoveryQuality(options, 2, 1080)).toBeNull()
})
