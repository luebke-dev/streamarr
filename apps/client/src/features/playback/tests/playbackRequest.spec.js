import { expect, it } from 'vitest'
import { playbackRequest, restartRequest } from '../playbackRequest'

it('keeps explicit zeroes from a remote play and ignores malformed route options', () => {
  const { options, override } = playbackRequest(
    {
      t: ['0', '40'],
      audio_stream_index: '0',
      subtitle_stream_index: '-1',
      media_source_id: ['chosen', 'other'],
      profile_id: 'abc',
      device_guid: 'phone',
    },
    { lastPosition: 50, savedAudio: 4, confirmedQuality: 'confirmed' },
  )
  expect(override).toBe(0)
  expect(options).toMatchObject({
    start_position: 0,
    audio_track: 0,
    media_source_id: 'chosen',
    profile_id: 'abc',
    device_guid: 'phone',
    confirmed_quality: 'confirmed',
  })
  expect(options).not.toHaveProperty('subtitle_stream_index')
  expect(playbackRequest({ t: 'garbage' }, { lastPosition: 38, savedAudio: 0 })).toMatchObject({
    override: null,
    options: { start_position: 38, audio_track: 0 },
  })
})

it('preserves the selected level on a retry and clears both limits on automatic', () => {
  const manual = restartRequest({ profile_id: 'a' }, 4, { height: 2160, source: 'f' })
  const retry = restartRequest(manual, 12, { fallback: true, native: true, paused: true })
  expect(retry).toMatchObject({
    media_source_id: 'f',
    start_position: 12,
    profile_id: 'a',
    resolution: '3840x2160',
    client_max_resolution: '4k',
    supported_video_codecs: 'h264',
    startPaused: true,
  })
  const automatic = restartRequest(retry, 21, { height: null })
  expect(automatic).not.toHaveProperty('resolution')
  expect(automatic).not.toHaveProperty('client_max_resolution')
  expect(manual.start_position).toBe(4)
})
