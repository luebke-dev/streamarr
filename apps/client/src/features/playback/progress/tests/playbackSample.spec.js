import { afterEach, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import {
  audioSample,
  clientSample,
  describeAudio,
  gameSample,
  videoSample,
} from '../playbackSample'
afterEach(() => vi.unstubAllGlobals())

it('only reports known, low-cardinality network types and bounded screen pixels', () => {
  vi.stubGlobal('screen', { width: 390, height: 844 })
  vi.stubGlobal('devicePixelRatio', 3)
  expect(clientSample('wifi')).toEqual({
    client: 'browser',
    display_resolution: '1170x2532',
    network: 'wifi',
  })
  expect(clientSample('unknown-network-name').network).toBeUndefined()
  vi.stubGlobal('screen', { width: -1, height: 99999 })
  expect(clientSample().display_resolution).toBeUndefined()
})
it('prefers decoded size and post-conversion codecs without copying the stream object', () => {
  const info = {
    source_file: {
      width: 3840,
      height: 2160,
      video_codec: 'hevc',
      audio_codec: 'aac',
      path: 'never-share',
    },
    transcoding: { resolution: '1920x1080', video_codec: 'h264', audio_codec: 'copy' },
    token: 'never-share',
  }
  expect(videoSample(info, 'direct_play')).toMatchObject({
    stream_resolution: '3840x2160',
    video_codec: 'hevc',
  })
  const result = videoSample(info, 'transcode', { videoWidth: () => 1280, videoHeight: () => 720 })
  expect(result).toMatchObject({
    method: 'transcode',
    stream_resolution: '1280x720',
    video_codec: 'h264',
    audio_codec: 'aac',
  })
  expect(JSON.stringify(result)).not.toContain('never-share')
  expect(videoSample(info, 'transcode').stream_resolution).toBe('1920x1080')
})
it('separates preloading from playback and exposes no audio URL or cached token', () => {
  const song = {}
  const queued = {}
  describeAudio(song, { audio_only: true, audio_codec: 'flac', token: 'never-share' })
  describeAudio(reactive(queued), null)
  expect(audioSample(reactive(song))).toMatchObject({ method: 'audio', audio_codec: 'flac' })
  expect(JSON.stringify(audioSample(song))).not.toContain('never-share')
  expect(audioSample(queued).method).toBe('offline')
})
it('does not infer a direct game connection from unknown WebRTC stats', () => {
  expect(gameSample({ route: 'unknown' }).connection).toBeUndefined()
  expect(gameSample({ route: 'turn', cellular: true, audioCodec: 'opus' })).toMatchObject({
    network: 'cellular',
    connection: 'turn',
    audio_codec: 'opus',
  })
})
