import { expect, it } from 'vitest'
import { playbackMimeType } from 'src/features/playback/playbackSource'

const files = [
  { guid: 'a', file_path: '/library/film.mkv' },
  { guid: 'b', file_name: 'film.WEBM' },
]

it('selects a playback engine for an extensionless direct URL using the server selection', () => {
  const response = {
    direct_play: true,
    direct_file_url: '/api/stream/file?token=test',
    stream_info: { source_file: { file_name: 'movie.mp4' } },
  }
  expect(playbackMimeType(response, files)).toBe('video/mp4')
  expect(playbackMimeType({ media_source_id: 'b' }, files)).toBe('video/webm')
  expect(playbackMimeType({ stream_info: { source_file: { file_guid: 'a' } } }, files)).toBe(
    'video/x-matroska',
  )
})

it('preserves HLS for transcodes and handles offline files and music', () => {
  expect(playbackMimeType({ session_id: 'hls' }, files)).toBe('application/x-mpegURL')
  expect(playbackMimeType({ direct_file_url: 'blob:file' }, [{ filename: 'film.m4v' }])).toBe(
    'video/mp4',
  )
  expect(playbackMimeType({}, [{ file_name: 'album.flac' }], true)).toBe('audio/flac')
  expect(playbackMimeType({}, [], true)).toBe('audio/mpeg')
})
